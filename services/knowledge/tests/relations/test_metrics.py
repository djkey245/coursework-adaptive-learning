import pytest

from al.relations.metrics import (
    THRESHOLD_GRID,
    accepted_types,
    agreement,
    coverage,
    ece,
    label_items,
    pick_threshold,
    precision_recall,
    wilson_lower,
)


def test_wilson_lower_all_correct():
    assert wilson_lower(30, 30) == pytest.approx(0.886, abs=0.002)


def test_wilson_lower_empty():
    assert wilson_lower(0, 0) == 0.0


def test_wilson_lower_below_point_estimate():
    assert 0.0 < wilson_lower(45, 50) < 0.9


def test_grid():
    assert THRESHOLD_GRID[0] == pytest.approx(0.5)
    assert THRESHOLD_GRID[-1] == pytest.approx(0.95)
    assert len(THRESHOLD_GRID) == 10


def _synthetic() -> tuple[list[float], list[bool]]:
    """Точність 0.85 нижче 0.7 (p=0.68) і 0.95 від 0.7 (p=0.8)."""
    ps = [0.68] * 200 + [0.8] * 100
    ys = [True] * 170 + [False] * 30 + [True] * 95 + [False] * 5
    return ps, ys


def test_pick_threshold_synthetic():
    ps, ys = _synthetic()
    assert pick_threshold(ps, ys) == pytest.approx(0.7)


def test_pick_threshold_unreachable():
    ps = [0.9] * 100
    ys = [True, False] * 50
    assert pick_threshold(ps, ys) is None


def test_pick_threshold_needs_min_n():
    assert pick_threshold([0.9] * 10, [True] * 10) is None
    assert pick_threshold([0.9] * 20, [True] * 20) == pytest.approx(0.5)


def test_ece_perfect_and_miscalibrated():
    assert ece([1.0, 0.0], [True, False]) == pytest.approx(0.0)
    # Усі p=0.9, правильних половина → ECE 0.4.
    assert ece([0.9] * 10, [True, False] * 5) == pytest.approx(0.4)
    assert ece([], []) == 0.0


def test_precision_recall():
    ps = [0.9, 0.8, 0.4, 0.7]
    ys = [True, False, True, True]
    r = precision_recall(ps, ys, 0.6)
    assert (r.tp, r.accepted, r.positives) == (2, 3, 3)
    assert r.precision == pytest.approx(2 / 3)
    assert r.recall == pytest.approx(2 / 3)
    empty = precision_recall([0.1], [False], 0.6)
    assert empty.precision is None and empty.recall is None


def test_label_items_directed():
    p = {"explains_AB": 0.9, "explains_BA": 0.2}
    assert label_items("explains", p, {"explains": "A->B"}) == [(0.9, True), (0.2, False)]
    assert label_items("explains", p, {"explains": "B->A"}) == [(0.9, False), (0.2, True)]
    assert label_items("explains", p, {"explains": "none"}) == [(0.9, False), (0.2, False)]
    # Стрілка «→» нормалізується.
    assert label_items("explains", p, {"explains": "A→B"})[0] == (0.9, True)


def test_label_items_precedes_unknown_excluded():
    p = {"precedes_AB": 0.7, "precedes_BA": 0.1}
    assert label_items("precedes", p, {"precedes": "unknown"}) == []
    assert label_items("precedes", p, {"precedes": "B->A"}) == [(0.7, False), (0.1, True)]


def test_label_items_undirected_and_missing_p():
    assert label_items("confusable", {"confusable": 0.8}, {"confusable": "yes"}) == [(0.8, True)]
    assert label_items("confusable", {"conflict": 0.8}, {"confusable": "yes"}) == []
    assert label_items("explains", {"conflict": 0.1}, {"explains": "A->B"}) == []


def test_accepted_types_links_keys():
    p = {"explains_ab": 0.95, "precedes_ba": 0.7, "confusable": 0.4, "conflict": 0.9}
    th = {"explains": 0.9, "precedes": 0.6, "confusable": 0.5, "conflict": None}
    assert accepted_types(p, th) == {"explains", "precedes"}
    assert accepted_types(p, {}) == set()


def test_coverage():
    edges = [("a", "b"), ("a", "c")]
    per_unit, share, n = coverage(edges, ["a", "b", "c", "d"])
    assert per_unit == pytest.approx(1.0)  # 2 зв'язки × 2 кінці / 4 ОЗ
    assert share == pytest.approx(0.75)
    assert n == 3
    assert coverage([], []) == (0.0, 0.0, 0)


def test_coverage_ignores_unknown_units():
    _, share, n = coverage([("a", "x")], ["a", "b"])
    assert n == 1 and share == pytest.approx(0.5)


def test_agreement():
    assert agreement(["a", "b", "c"], ["a", "b", "d"]) == pytest.approx(2 / 3)
    assert agreement([], []) is None
