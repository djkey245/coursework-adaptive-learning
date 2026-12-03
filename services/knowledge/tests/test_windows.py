"""Тести вікон екстракції за деревом (експеримент 09)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from al.windows import plan_windows


@dataclass
class N:
    title: str
    page_start: int
    page_end: int
    parent_id: uuid.UUID | None = None
    level: int = 1
    id: uuid.UUID = field(default_factory=uuid.uuid4)


@dataclass
class C:
    ordinal: int
    page_start: int
    page_end: int


def _tree():
    """Книга: розділ 30 с. (вступ + § 1 на 12 с. з пунктами + § 2 на 4 с. + § 3 на 3 с.)."""
    part = N("Розділ 1", 1, 30)
    intro = C(0, 1, 1)
    p1 = N("§ 1", 2, 13, part.id, 2)
    p1_points = [N(f"{i}.", 2 + 3 * i, 4 + 3 * i, p1.id, 3) for i in range(4)]
    p2 = N("§ 2", 14, 17, part.id, 2)
    p3 = N("§ 3", 18, 20, part.id, 2)
    children = {part.id: [p1, p2, p3], p1.id: p1_points}
    chunks = {part.id: [intro], p2.id: [C(20, 14, 17)], p3.id: [C(21, 18, 20)]}
    for i, pt in enumerate(p1_points):
        chunks[pt.id] = [C(1 + i, pt.page_start, pt.page_end)]
    return part, p1, p2, p3, children, chunks


def test_small_section_goes_whole() -> None:
    part, p1, p2, p3, children, chunks = _tree()
    ws = plan_windows([p2], children, chunks, max_pages=10)
    assert [(w.anchor.title, [c.ordinal for c in w.chunks]) for w in ws] == [("§ 2", [20])]


def test_large_section_splits_into_subsections_and_merges_small_neighbours() -> None:
    part, p1, p2, p3, children, chunks = _tree()
    ws = plan_windows([part], children, chunks, max_pages=10)
    got = [(w.anchor.title, [c.ordinal for c in w.chunks], w.pages) for w in ws]
    # § 1 (12 с.) > 10 → пункти по 3 с., сусідні пункти об'єднуються до 9 с.; шматки § 1
    # не змішуються ні зі вступом розділу, ні з § 2; § 2 і § 3 разом 7 с. — одне вікно.
    assert got == [
        ("Розділ 1", [0], 1),
        ("§ 1", [1, 2, 3], 9),
        ("3.", [4], 3),
        ("Розділ 1", [20, 21], 7),
    ]
    all_ordinals = sorted(c.ordinal for w in ws for c in w.chunks)
    assert all_ordinals == [0, 1, 2, 3, 4, 20, 21]


def test_without_merge_every_leaf_is_its_own_window() -> None:
    part, p1, p2, p3, children, chunks = _tree()
    ws = plan_windows([part], children, chunks, max_pages=3, merge=False)
    assert [w.anchor.title for w in ws] == ["Розділ 1", "0.", "1.", "2.", "3.", "§ 2", "§ 3"]
