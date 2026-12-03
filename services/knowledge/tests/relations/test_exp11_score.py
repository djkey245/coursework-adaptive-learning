import importlib.util
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

_DIR = Path(__file__).resolve().parents[4] / "research/experiments/11-zviazky-oz"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


sc = _load("exp11_score", _DIR / "score.py")

T0 = datetime(2026, 11, 28, 18, 0, tzinfo=UTC)


# ── (a) key.p == links.p ────────────────────────────────────────────────────


def _key(i: int, p: dict) -> dict:
    return {"id": f"k{i}", "orig_a": f"a{i}", "orig_b": f"b{i}", "a_unit": f"b{i}", "p": p}


def test_links_match_ok_and_skips_empty_p():
    links = [{"a": "a1", "b": "b1", "p": {"conflict": 0.1}}]
    keys = [_key(1, {"conflict": 0.1}), _key(2, {})]
    assert sc.check_links_match(keys, links) == (1, 0)


def test_links_match_counts_changed_and_missing():
    links = [
        {"a": "a1", "b": "b1", "p": {"conflict": 0.2}},  # інший p
        {"a": "b3", "b": "a3", "p": {"conflict": 0.1}},  # інший порядок — не та пара
    ]
    keys = [_key(1, {"conflict": 0.1}), _key(2, {"conflict": 0.1}), _key(3, {"conflict": 0.1})]
    assert sc.check_links_match(keys, links) == (3, 3)


# ── (b) вікно прогону relate ────────────────────────────────────────────────


def _calls(start: datetime, n: int, cached: int, role: str = "relate") -> list[tuple]:
    return [(role, i < cached, start + timedelta(seconds=i * 0.1)) for i in range(n)]


def test_window_by_mtime_when_counts_match():
    rows = _calls(T0, 10, 3)
    w = (T0 - timedelta(seconds=1), T0 + timedelta(seconds=5))
    sel = sc.select_run_window(rows, w, expected_calls=10, expected_billed=7)
    assert sel["method"] == "mtime" and sel["window"] == w


def test_window_by_count_when_mtime_is_wrong():
    run1 = _calls(T0, 8, 0)
    run2 = _calls(T0 + timedelta(minutes=10), 10, 3)
    run3 = _calls(T0 + timedelta(minutes=20), 10, 0, role="relate")  # інша кількість кешу
    later = T0 + timedelta(hours=2)  # mtime копії файлу
    sel = sc.select_run_window(run1 + run2 + run3, (later - timedelta(minutes=4), later), 10, 7)
    assert sel["method"] == "count"
    a, b = sel["window"]
    assert a == run2[0][2] and b == run2[-1][2]


def test_window_none_when_nothing_or_ambiguous():
    later = T0 + timedelta(hours=2)
    w = (later - timedelta(minutes=4), later)
    none = sc.select_run_window(_calls(T0, 5, 0), w, 10, 7)
    assert none["window"] is None and "0" in none["note"]
    two = _calls(T0, 10, 3) + _calls(T0 + timedelta(minutes=10), 10, 3)
    amb = sc.select_run_window(two, w, 10, 7)
    assert amb["window"] is None and "неоднозначно" in amb["note"]


def test_window_ignores_other_roles():
    rows = _calls(T0, 10, 3) + _calls(T0, 50, 0, role="entities")
    w = (T0 - timedelta(seconds=1), T0 + timedelta(seconds=10))
    assert sc.select_run_window(rows, w, 10, 7)["method"] == "mtime"


# ── словник міток ───────────────────────────────────────────────────────────

_PAIR = {
    "id": "x-p001",
    "explains": "A->B",
    "precedes": "unknown",
    "confusable": "no",
    "contrasts": "no",
    "conflict": "no",
    "in_book_not_in_quotes": "no",
    "note": "",
}


def test_validate_label_accepts_valid_and_arrow():
    sc.validate_label("pairs", _PAIR, "f.jsonl")
    sc.validate_label("pairs", {**_PAIR, "explains": "B→A"}, "f.jsonl")
    sc.validate_label("merges", {"id": "m1", "same": "yes"}, "f.jsonl")


def test_validate_label_unknown_value_fails_with_file_and_id():
    with pytest.raises(sc.LabelError, match=r"f\.jsonl: x-p001: explains='maybe'"):
        sc.validate_label("pairs", {**_PAIR, "explains": "maybe"}, "f.jsonl")
    with pytest.raises(sc.LabelError, match="e1: немає поля name_ok"):
        sc.validate_label("entities", {"id": "e1", "about": "yes"}, "e.jsonl")


def test_validate_label_missing_field_fails():
    row = {k: v for k, v in _PAIR.items() if k != "conflict"}
    with pytest.raises(sc.LabelError, match=r"g\.jsonl: x-p001: немає поля conflict"):
        sc.validate_label("pairs", row, "g.jsonl")


def test_labels_by_id_validates_file(tmp_path):
    f = tmp_path / "bad.jsonl"
    f.write_text('{"id": "m1", "same": "perhaps", "note": ""}\n', encoding="utf-8")
    with pytest.raises(sc.LabelError, match="bad.jsonl: m1"):
        sc.labels_by_id([f], "merges")


def test_check_key_format_old_key_clear_exit():
    new = {"id": "k1", "p": {"conflict": 0.1}, "orig_a": "a", "orig_b": "b", "p_task": {}}
    sc.check_key_format([new, {"id": "k2", "p": {}}], "bk", "key")  # без p — не перевіряється
    with pytest.raises(SystemExit, match="build_eval.py bk --only pairs"):
        sc.check_key_format([new, {"id": "k3", "p": {"conflict": 0.2}}], "bk", "key")
