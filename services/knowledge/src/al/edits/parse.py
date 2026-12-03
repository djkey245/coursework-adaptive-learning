"""Розбір текстового повідомлення учня у типізовані операції з перевіркою ID."""

from __future__ import annotations

from datetime import date
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from al.edits.ops import (
    AddPrerequisite,
    ClarifyResult,
    ExcludeSphere,
    IncludeSphere,
    MarkKnown,
    Op,
    OpsResult,
    ParseResult,
    RemovePrerequisite,
    UnmarkKnown,
)
from al.graph import GraphView, canonical_id
from al.llm.base import CallMeta, GenerativeClient
from al.prompts.registry import render as render_prompt
from al.roadmap.model import Roadmap


class _EditParseOut(BaseModel):
    ops: list[Op] = Field(default_factory=list)
    explanation: str = ""
    clarify_question: str | None = None


def _resolve_sphere_id(session: Session, graph: GraphView, sid: UUID) -> UUID | None:
    try:
        canon = canonical_id(session, sid)
    except KeyError:
        return None
    if canon not in graph.spheres:
        return None
    return canon


def parse_edit(
    message: str,
    graph: GraphView,
    roadmap: Roadmap,
    gen: GenerativeClient,
    model: str,
    session: Session,
    *,
    hours_per_week: float = 0.0,
    deadline: date | None = None,
    prompt_ref: str | None = "edit_parse@v1",
    thinking: str | int | None = None,
) -> ParseResult:
    """Розбирає правку через LLM і замінює всі ID сфер канонічними."""
    in_roadmap = {sid for st in roadmap.stages for sid in st.todo_ids()}
    catalog_lines = [
        f"- {s.id} | {s.name}" + (" [у роадмапі]" if s.id in in_roadmap else "")
        for s in sorted(graph.spheres.values(), key=lambda x: x.book_order)
    ]
    prompt_text = render_prompt(
        prompt_ref or "edit_parse@v1",
        message=message,
        hours_per_week=hours_per_week,
        deadline=deadline.isoformat() if deadline else "не задано",
        catalog="\n".join(catalog_lines),
    )
    out = gen.generate(
        prompt_text,
        _EditParseOut,
        model=model,
        meta=CallMeta(step="edit_parse", role="edit_parser", prompt=prompt_ref),
        thinking=thinking,
    )
    if not out.ops:
        return ClarifyResult(
            question=out.clarify_question
            or "Не вдалося однозначно визначити правку. Уточніть, що саме змінити."
        )

    resolved_ops: list[Op] = []
    for op in out.ops:
        if isinstance(op, (MarkKnown, UnmarkKnown, ExcludeSphere, IncludeSphere)):
            canon = _resolve_sphere_id(session, graph, op.sphere_id)
            if canon is None:
                return ClarifyResult(
                    question=f"Сферу {op.sphere_id} не знайдено в графі. Уточніть її назву."
                )
            resolved_ops.append(op.model_copy(update={"sphere_id": canon}))
        elif isinstance(op, (AddPrerequisite, RemovePrerequisite)):
            c_src = _resolve_sphere_id(session, graph, op.src_id)
            c_dst = _resolve_sphere_id(session, graph, op.dst_id)
            if c_src is None or c_dst is None:
                return ClarifyResult(
                    question="Не вдалося знайти одну зі згаданих сфер у графі. Уточніть назви."
                )
            resolved_ops.append(op.model_copy(update={"src_id": c_src, "dst_id": c_dst}))
        else:
            resolved_ops.append(op)

    return OpsResult(ops=resolved_ops, explanation=out.explanation)
