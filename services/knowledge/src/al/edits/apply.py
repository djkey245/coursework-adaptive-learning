"""Застосування операцій правок, diff та попередній перегляд роадмапу."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import date
from uuid import UUID

from pydantic import BaseModel

from al.config import RoadmapParams
from al.edits.ops import (
    AddPrerequisite,
    ChangeGoal,
    EditRejected,
    ExcludeSphere,
    IncludeSphere,
    MarkKnown,
    Op,
    RemovePrerequisite,
    SetDeadline,
    SetTimeBudget,
    UnmarkKnown,
)
from al.graph import GraphView
from al.llm.base import DecisionClient
from al.roadmap.mastery import Level
from al.roadmap.model import CycleError, Overrides, Roadmap
from al.roadmap.plan import plan
from al.roadmap.targets import select_targets
from al.roadmap.timing import schedule


class RoadmapDiff(BaseModel):
    added: list[UUID]
    removed: list[UUID]
    minutes_delta: int
    fits_before: bool | None
    fits_after: bool | None


def _roadmap_spheres(rm: Roadmap) -> list[UUID]:
    seen: set[UUID] = set()
    ordered: list[UUID] = []
    for st in rm.stages:
        for sid in st.todo_ids():
            if sid not in seen:
                seen.add(sid)
                ordered.append(sid)
    return ordered


def apply_ops(overrides: Overrides, ops: list[Op]) -> Overrides:
    """Чиста функція застосування списку операцій до Overrides."""
    known = set(overrides.known)
    unknown = set(overrides.unknown)
    excluded = set(overrides.excluded)
    included = set(overrides.included)
    extra_edges = set(overrides.extra_edges)
    removed_edges = set(overrides.removed_edges)
    hours = overrides.hours_per_week
    deadline = overrides.deadline
    goal = overrides.goal

    for op in ops:
        if isinstance(op, MarkKnown):
            known.add(op.sphere_id)
            unknown.discard(op.sphere_id)
        elif isinstance(op, UnmarkKnown):
            known.discard(op.sphere_id)
        elif isinstance(op, ExcludeSphere):
            excluded.add(op.sphere_id)
            included.discard(op.sphere_id)
        elif isinstance(op, IncludeSphere):
            included.add(op.sphere_id)
            excluded.discard(op.sphere_id)
        elif isinstance(op, AddPrerequisite):
            pair = (op.src_id, op.dst_id)
            removed_edges.discard(pair)
            extra_edges.add(pair)
        elif isinstance(op, RemovePrerequisite):
            pair = (op.src_id, op.dst_id)
            extra_edges.discard(pair)
            removed_edges.add(pair)
        elif isinstance(op, SetTimeBudget):
            hours = op.hours_per_week
        elif isinstance(op, SetDeadline):
            deadline = op.deadline
        elif isinstance(op, ChangeGoal):
            goal = op.text

    return Overrides(
        known=known,
        unknown=unknown,
        excluded=excluded,
        included=included,
        extra_edges=extra_edges,
        removed_edges=removed_edges,
        hours_per_week=hours,
        deadline=deadline,
        goal=goal,
        history=list(overrides.history),
    )


def diff(before: Roadmap, after: Roadmap) -> RoadmapDiff:
    """Обчислює різницю сфер, хвилин і статусу дедлайну між двома роадмапами."""
    before_list = _roadmap_spheres(before)
    after_list = _roadmap_spheres(after)
    before_set = set(before_list)
    after_set = set(after_list)

    added = [sid for sid in after_list if sid not in before_set]
    removed = [sid for sid in before_list if sid not in after_set]
    return RoadmapDiff(
        added=added,
        removed=removed,
        minutes_delta=after.total_minutes - before.total_minutes,
        fits_before=before.fits_deadline,
        fits_after=after.fits_deadline,
    )


def preview(
    graph: GraphView,
    targets: list[UUID],
    overrides: Overrides,
    ops: list[Op],
    params: RoadmapParams,
    *,
    hours_per_week: float = 4.0,
    deadline: date | None = None,
    run_id: UUID | None = None,
    goal: str = "",
    dec: DecisionClient | None = None,
    target_model: str = "gemini-decision-1",
    today: date | None = None,
    levels_for: Callable[[Overrides], Mapping[UUID, Level] | None] | None = None,
) -> tuple[Roadmap, RoadmapDiff, list[UUID]]:
    """Будує роадмап до і після правок; CycleError перетворює на EditRejected з назвами сфер.

    Третій елемент — цілі, за якими збудовано роадмап «після» (нові після `change_goal`).
    `levels_for(overrides)` дає рівні сфер за тестом для відповідних правок учня (до і після),
    щоб перегляд збігався з роадмапом.
    """
    before_hours = (
        overrides.hours_per_week if overrides.hours_per_week is not None else hours_per_week
    )
    before_deadline = overrides.deadline if overrides.deadline is not None else deadline
    before_goal = overrides.goal or goal

    before_rm = schedule(
        plan(
            graph,
            targets,
            overrides,
            params,
            run_id=run_id,
            goal=before_goal,
            levels=levels_for(overrides) if levels_for else None,
        ),
        before_hours,
        before_deadline,
        today=today,
    )

    new_ov = apply_ops(overrides, ops)
    new_hours = new_ov.hours_per_week if new_ov.hours_per_week is not None else hours_per_week
    new_deadline = new_ov.deadline if new_ov.deadline is not None else deadline
    new_goal = new_ov.goal or goal

    new_targets = list(targets)
    if any(isinstance(op, ChangeGoal) for op in ops) and dec is not None:
        t_res = select_targets(new_goal, graph, dec, params, model=target_model)
        new_targets = t_res.spheres

    try:
        planned_after = plan(
            graph,
            new_targets,
            new_ov,
            params,
            run_id=run_id,
            goal=new_goal,
            levels=levels_for(new_ov) if levels_for else None,
        )
    except CycleError as exc:
        names = [graph.spheres[sid].name if sid in graph.spheres else str(sid) for sid in exc.cycle]
        raise EditRejected("Правка утворює цикл у передумовах: " + " → ".join(names)) from exc

    after_rm = schedule(planned_after, new_hours, new_deadline, today=today)
    return after_rm, diff(before_rm, after_rm), new_targets
