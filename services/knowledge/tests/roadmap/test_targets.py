"""Тести відбору цільових сфер для роадмапу (Review Focus 3)."""

from __future__ import annotations

from uuid import uuid4

import networkx as nx

from al.config import RoadmapParams
from al.graph import GraphView, SphereInfo
from al.llm.base import ProbSource, YesNo
from al.roadmap.targets import select_targets


def _make_graph(n: int) -> GraphView:
    spheres = {}
    g = nx.DiGraph()
    for i in range(n):
        sid = uuid4()
        spheres[sid] = SphereInfo(
            id=sid,
            name=f"Сфера {i}",
            description=f"Опис {i}",
            book_order=i,
            doc_node_id=None,
            unit_count=1,
            words=100,
        )
        g.add_node(sid)
    return GraphView(spheres=spheres, prereq=g)


class _ConstDec:
    def __init__(self, p: float) -> None:
        self.p = p

    def yes_no(self, context, questions, *, model, meta):
        return [YesNo(p_yes=self.p, source=ProbSource.native) for _ in questions]


def test_select_targets_none_match_needs_clarification() -> None:
    gv = _make_graph(5)
    res = select_targets("Невідома тема", gv, _ConstDec(0.1), RoadmapParams())  # type: ignore[arg-type]
    assert res.spheres == []
    assert res.needs_clarification is True


def test_select_targets_whole_book_goal_is_valid() -> None:
    """Ціль на всю книгу — не «нечітка»: усі сфери стають цілями без уточнення (ADR-0020)."""
    gv = _make_graph(10)
    res = select_targets("Уся книга", gv, _ConstDec(0.9), RoadmapParams())  # type: ignore[arg-type]
    assert len(res.spheres) == 10
    assert res.needs_clarification is False
