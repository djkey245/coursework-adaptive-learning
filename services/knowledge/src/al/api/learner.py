"""Ендпоінти учня: цілі, роадмап і правки. Стан учня приходить у запиті."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from al.api.book import ready_run
from al.api.deps import ClientsFactory, get_clients_factory, get_engine
from al.api.errors import ApiError
from al.config import RunConfig
from al.edits.apply import RoadmapDiff, apply_ops, preview
from al.edits.ops import ClarifyResult, EditRejected, Op
from al.edits.parse import parse_edit
from al.graph import GraphView, load_graph
from al.llm.base import Clients
from al.pipeline import make_clients
from al.roadmap.mastery import (
    Level,
    SelfLevel,
    claimed_spheres,
    direct_evidence,
    mastery_levels,
    prior_level,
)
from al.roadmap.model import (
    CycleError,
    FunnelAnswers,
    Mastery,
    Overrides,
    QuizAnswer,
    Roadmap,
)
from al.roadmap.plan import plan
from al.roadmap.render import render
from al.roadmap.skills import load_skills, skill_progress
from al.roadmap.targets import select_targets
from al.roadmap.timing import schedule

router = APIRouter(prefix="/runs/{run_id}", tags=["learner"])

MSG_UNKNOWN_SPHERE = "Деякі теми не належать до цієї книги."
MSG_CYCLE = "Правка створює цикл у плані."

Purpose = Literal["exam", "work", "interest", "other"]


class TargetsIn(BaseModel):
    goal: str = Field(min_length=1)


class TargetsOut(BaseModel):
    targets: list[UUID]
    probs: dict[UUID, float]
    needs_clarification: bool


class PlanIn(BaseModel):
    """Вхід плану: `overrides.goal`/`hours_per_week`/`deadline` мають пріоритет над однойменними полями верхнього рівня."""

    targets: list[UUID]
    goal: str
    purpose: Purpose | None = None
    overrides: Overrides = Field(default_factory=Overrides)
    hours_per_week: float = Field(gt=0.0)
    deadline: date | None = None
    # Сирі відповіді тесту рівня; рівні сфер Python щоразу рахує з них сам.
    quiz: list[QuizAnswer] = Field(default_factory=list)
    # Самооцінка учня з онбордингу й розділи, які він назвав відомими (якорі змісту, ADR-0026).
    self_level: SelfLevel | None = None
    known_sections: list[str] = Field(default_factory=list)


class RoadmapIn(PlanIn):
    render: bool = False


class EditPreviewIn(PlanIn):
    message: str = Field(min_length=1)


class EditOps(BaseModel):
    kind: Literal["ops"] = "ops"
    ops: list[Op]
    explanation: str
    diff: RoadmapDiff
    roadmap_after: Roadmap
    overrides_after: Overrides
    targets_after: list[UUID]


class EditClarify(BaseModel):
    kind: Literal["clarify"] = "clarify"
    question: str


class EditRejectedOut(BaseModel):
    kind: Literal["rejected"] = "rejected"
    reason: str


EditPreviewOut = Annotated[EditOps | EditClarify | EditRejectedOut, Field(discriminator="kind")]


class _Ctx:
    """Запуск, його конфіг і граф, завантажені один раз на запит."""

    def __init__(self, engine: Engine, run_id: UUID, body: PlanIn | None = None) -> None:
        self.engine = engine
        self.run_id = run_id
        self.quiz = body.quiz if body is not None else []
        self.self_level = body.self_level if body is not None else None
        sections = body.known_sections if body is not None else []
        with Session(engine) as s:
            run = ready_run(s, run_id)
            self.cfg = RunConfig.model_validate(run.config)
            self.graph: GraphView = load_graph(s, run_id)
            self.skills = load_skills(s, run_id)
            self.direct, self.unresolved = (
                direct_evidence(s, run_id, self.graph, self.quiz) if self.quiz else ({}, 0)
            )
            self.claimed = claimed_spheres(s, run_id, self.graph, sections)
        p = self.cfg.roadmap.mastery
        correct = sum(1 for a in self.quiz if a.correct)
        self.prior: Level = prior_level(len(self.quiz), correct, self.self_level, p)
        # Рівні рахуються, коли є хоч якесь свідчення: тест, самооцінка чи відомі розділи.
        self.assessed = bool(self.quiz or self.self_level or self.claimed)

    def levels(self, ov: Overrides) -> dict[UUID, Level] | None:
        """Рівні сфер за тестом і онбордингом для правок `ov`; `None`, коли свідчень не було."""
        if not self.assessed:
            return None
        return mastery_levels(
            self.graph,
            self.direct,
            ov,
            self.cfg.roadmap.mastery,
            claimed=self.claimed,
            prior=self.prior,
        )

    def finish(self, rm: Roadmap, ov: Overrides) -> Roadmap:
        """Роадмап із підсумком тесту й прогресом навичок (відомі: явно та за тестом)."""
        levels = self.levels(ov) or {}
        tested_known = {sid for sid, lvl in levels.items() if lvl == "known"}
        plan_ids = {sid for st in rm.stages for sid in st.todo_ids()}
        update: dict[str, object] = {
            "skills": skill_progress(self.skills, ov.known | tested_known, plan_ids)
        }
        if self.assessed:
            update["mastery"] = Mastery(
                known=sorted(tested_known - ov.known, key=_order(self.graph)),
                review=_by_level(self.graph, levels, "review"),
                focus=_by_level(self.graph, levels, "focus"),
                answered=len(self.quiz),
                unresolved=self.unresolved,
            )
        return rm.model_copy(update=update)

    def check_ids(self, *ids: UUID) -> None:
        """422 `unknown_sphere`, якщо серед ID є сфера не з цього запуску (усі — у details)."""
        bad = sorted({str(i) for i in ids if i not in self.graph.spheres})
        if bad:
            raise ApiError("unknown_sphere", MSG_UNKNOWN_SPHERE, details={"ids": bad})


def _order(graph: GraphView) -> Callable[[UUID], int]:
    """Ключ сортування сфер за порядком у книзі."""
    return lambda sid: graph.spheres[sid].book_order


def _by_level(graph: GraphView, levels: dict[UUID, Level], level: Level) -> list[UUID]:
    return sorted((sid for sid, lvl in levels.items() if lvl == level), key=_order(graph))


def _override_ids(ov: Overrides) -> list[UUID]:
    edges = [i for pair in (*ov.extra_edges, *ov.removed_edges) for i in pair]
    return [*ov.known, *ov.unknown, *ov.excluded, *ov.included, *edges]


def _clients(factory: ClientsFactory | None, ctx: _Ctx) -> Clients:
    if factory is not None:
        return factory(ctx.run_id, ctx.cfg)
    return make_clients(ctx.engine, ctx.run_id, ctx.cfg)


def _effective(body: PlanIn) -> tuple[str, float, date | None]:
    """Ціль, години й дедлайн: правки учня (`overrides`) мають пріоритет над запитом."""
    ov = body.overrides
    return (
        ov.goal or body.goal,
        ov.hours_per_week if ov.hours_per_week is not None else body.hours_per_week,
        ov.deadline if ov.deadline is not None else body.deadline,
    )


def _plan(ctx: _Ctx, body: PlanIn) -> Roadmap:
    goal, hours, deadline = _effective(body)
    try:
        rm = plan(
            ctx.graph,
            body.targets,
            body.overrides,
            ctx.cfg.roadmap,
            run_id=ctx.run_id,
            goal=goal,
            levels=ctx.levels(body.overrides),
        )
    except CycleError as exc:
        raise _cycle_error(exc) from exc
    return ctx.finish(schedule(rm, hours, deadline), body.overrides)


def _cycle_error(exc: CycleError) -> ApiError:
    return ApiError("cycle", MSG_CYCLE, details={"cycle": [str(i) for i in exc.cycle]})


@router.post("/targets", response_model=TargetsOut)
def post_targets(
    run_id: UUID,
    body: TargetsIn,
    engine: Engine = Depends(get_engine),
    factory: ClientsFactory | None = Depends(get_clients_factory),
) -> TargetsOut:
    ctx = _Ctx(engine, run_id)
    step = ctx.cfg.steps["roadmap_targets"]
    res = select_targets(
        body.goal,
        ctx.graph,
        _clients(factory, ctx).dec,
        ctx.cfg.roadmap,
        model=step.model,
        prompt_ref=step.prompt,
    )
    return TargetsOut(
        targets=res.spheres, probs=res.probs, needs_clarification=res.needs_clarification
    )


@router.post("/roadmap", response_model=Roadmap)
def post_roadmap(
    run_id: UUID,
    body: RoadmapIn,
    engine: Engine = Depends(get_engine),
    factory: ClientsFactory | None = Depends(get_clients_factory),
) -> Roadmap:
    ctx = _Ctx(engine, run_id, body)
    ctx.check_ids(*body.targets, *_override_ids(body.overrides))
    rm = _plan(ctx, body)
    if not body.render:
        return rm
    step = ctx.cfg.steps["roadmap_render"]
    answers = FunnelAnswers(
        goal=rm.goal,
        purpose=body.purpose,
        hours_per_week=_effective(body)[1],
        deadline=_effective(body)[2],
    )
    return render(
        rm,
        ctx.graph,
        answers,
        _clients(factory, ctx).gen,
        step.model,
        prompt_ref=step.prompt,
        thinking=step.thinking,
    )


@router.post("/edits/preview", response_model=EditPreviewOut)
def post_edits_preview(
    run_id: UUID,
    body: EditPreviewIn,
    engine: Engine = Depends(get_engine),
    factory: ClientsFactory | None = Depends(get_clients_factory),
) -> EditOps | EditClarify | EditRejectedOut:
    ctx = _Ctx(engine, run_id, body)
    ctx.check_ids(*body.targets, *_override_ids(body.overrides))
    cfg = ctx.cfg
    goal, hours, deadline = _effective(body)
    current = _plan(ctx, body)
    clients = _clients(factory, ctx)
    step = cfg.steps["edit_parse"]
    with Session(engine) as s:
        parsed = parse_edit(
            body.message,
            ctx.graph,
            current,
            clients.gen,
            step.model,
            s,
            hours_per_week=hours,
            deadline=deadline,
            prompt_ref=step.prompt,
            thinking=step.thinking,
        )
    if isinstance(parsed, ClarifyResult):
        return EditClarify(question=parsed.question)
    try:
        after, rm_diff, targets_after = preview(
            ctx.graph,
            body.targets,
            body.overrides,
            parsed.ops,
            cfg.roadmap,
            hours_per_week=hours,
            deadline=deadline,
            run_id=run_id,
            goal=goal,
            dec=clients.dec,
            target_model=cfg.steps["roadmap_targets"].model,
            levels_for=ctx.levels,
        )
    except EditRejected as exc:
        return EditRejectedOut(reason=exc.reason)
    overrides_after = apply_ops(body.overrides, parsed.ops)
    return EditOps(
        ops=parsed.ops,
        explanation=parsed.explanation,
        diff=rm_diff,
        roadmap_after=ctx.finish(after, overrides_after),
        overrides_after=overrides_after,
        targets_after=targets_after,
    )
