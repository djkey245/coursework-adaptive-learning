import importlib.util
from pathlib import Path

_P = Path(__file__).resolve().parents[4] / "research/experiments/11-zviazky-oz/common.py"
_spec = importlib.util.spec_from_file_location("exp11_common", _P)
common = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(common)


def test_budget_line_within() -> None:
    assert "в межах" in common.budget_line(0.05, 0.08)


def test_budget_line_exceeded() -> None:
    line = common.budget_line(0.279, 0.08)
    assert "УВАГА" in line and "0.199" in line


def _e(i: int, name: str, kind: str):
    from al.relations.entities import Entity

    return Entity(id=i, name=name, kind=kind)  # type: ignore[arg-type]


def test_same_name_pairs_only_different_kind() -> None:
    from al.relations.entities import norm_text

    ents = [_e(0, "СРСР", "org"), _e(1, "срср", "place"), _e(2, "СРСР", "org"), _e(3, "США", "org")]
    assert common.same_name_pairs(ents, norm_text) == {(0, 1), (1, 2)}


def test_cosine_pairs_any_kind_unique_no_self() -> None:
    ents = [_e(0, "a", "org"), _e(1, "b", "place"), _e(2, "c", "person")]
    vecs = [[1.0, 0.0], [0.99, 0.01], [0.0, 1.0]]
    assert common.cosine_pairs(ents, vecs, 0.85, 3) == [(0, 1)]


def test_same_name_pairs_three_or_more() -> None:
    from al.relations.entities import norm_text

    ents = [_e(0, "США", "org"), _e(1, "США", "place"), _e(2, "США", "concept")]
    assert common.same_name_pairs(ents, norm_text) == {(0, 1), (0, 2), (1, 2)}


def test_cosine_pairs_top_limit_and_min_cos_boundary() -> None:
    ents = [_e(i, f"n{i}", "org") for i in range(4)]
    vecs = [[1.0, 0.0]] * 4
    # top=1: кожна бере одного найближчого, пар не більше за вузли
    assert len(common.cosine_pairs(ents, vecs, 0.85, 1)) <= 4
    assert len(common.cosine_pairs(ents, vecs, 0.85, 3)) == 6
    # рівно на порозі cos=1.0 — включається, вище порогу — ні
    assert common.cosine_pairs(ents[:2], vecs[:2], 1.0, 3) == [(0, 1)]
    assert common.cosine_pairs(ents[:2], vecs[:2], 1.0001, 3) == []
