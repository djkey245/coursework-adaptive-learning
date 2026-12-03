"""Тести метрик P/R/F1 та калібрування ECE."""

from __future__ import annotations

from uuid import uuid4

import networkx as nx
import pytest

from al.gold.compare import compute_ece
from al.gold.match import Matching
from al.gold.metrics import evaluate
from al.graph import GraphView, SphereInfo


def test_ece_zero_for_perfect_predictions() -> None:
    ece = compute_ece([1.0, 1.0, 0.0, 0.0], [1, 1, 0, 0])
    assert ece == pytest.approx(0.0)


def test_evaluate_partial_match() -> None:
    p1, p2 = uuid4(), uuid4()
    g1, g2 = uuid4(), uuid4()
    pred = GraphView(
        spheres={
            p1: SphereInfo(p1, "A", "", 0, None, 0, 0),
            p2: SphereInfo(p2, "B", "", 1, None, 0, 0),
        },
        prereq=nx.DiGraph([(p1, p2)]),
    )
    gold = GraphView(
        spheres={
            g1: SphereInfo(g1, "A", "", 0, None, 0, 0),
            g2: SphereInfo(g2, "B", "", 1, None, 0, 0),
        },
        prereq=nx.DiGraph([(g1, g2)]),
    )
    rep = evaluate(pred, gold, Matching(pairs={p1: g1, p2: g2}))
    assert rep.spheres.f1 == 1.0
    assert rep.prerequisites.f1 == 1.0
