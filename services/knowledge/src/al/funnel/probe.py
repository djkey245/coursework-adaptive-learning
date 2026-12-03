"""Детермінований вибір наступної сфери для перевірки рівня (KST)."""

from __future__ import annotations

from collections.abc import Iterable
from uuid import UUID

from pydantic import BaseModel, Field

from al.graph import GraphView


class ProbeState(BaseModel):
    known: set[UUID] = Field(default_factory=set)
    unknown: set[UUID] = Field(default_factory=set)
    asked: list[UUID] = Field(default_factory=list)
    skipped: set[UUID] = Field(default_factory=set)


def next_probe(
    graph: GraphView,
    targets: Iterable[UUID],
    state: ProbeState,
    max_questions: int,
) -> UUID | None:
    """Обирає серед предків цілі сферу з максимальною глибиною (нічия -> більший book_order)."""
    if len(state.asked) >= max_questions:
        return None
    target_set = set(targets)
    candidates = (
        (graph.ancestors(target_set) - target_set)
        - state.known
        - state.unknown
        - state.skipped
        - set(state.asked)
    )
    if not candidates:
        return None
    depths = graph.depth()
    return max(
        candidates,
        key=lambda sid: (depths.get(sid, 0), graph.spheres[sid].book_order),
    )


def apply_answer(
    graph: GraphView,
    state: ProbeState,
    sphere: UUID,
    correct: bool,
) -> ProbeState:
    """Оновлює стан знань: правильна відповідь позначає сферу та всіх її предків відомими."""
    asked = [*state.asked, sphere]
    if correct:
        known = state.known | {sphere} | graph.ancestors([sphere])
        unknown = set(state.unknown)
    else:
        known = set(state.known)
        unknown = state.unknown | {sphere}
    return ProbeState(
        known=known,
        unknown=unknown,
        asked=asked,
        skipped=set(state.skipped),
    )
