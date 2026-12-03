import importlib.util
import json
import random
import sys
from pathlib import Path

import pytest

_DIR = Path(__file__).resolve().parents[4] / "research/experiments/11-zviazky-oz"
sys.path.insert(0, str(_DIR))


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


be = _load("exp11_build_eval", _DIR / "build_eval.py")
cl = _load("exp11_check_labels", _DIR / "eval/check_labels.py")


def _row(i: int, p: dict, code: bool = False) -> dict:
    return {
        "a": f"a{i}",
        "b": f"b{i}",
        "sources": ["window"],
        "p": p,
        "code_precedes": code,
        "code_dir": "ab" if code else None,
    }


def test_type_of_takes_max_over_directions_and_types() -> None:
    assert be.type_of({"explains_ab": 0.2, "explains_ba": 0.7, "precedes_ab": 0.5}) == (
        "explains",
        0.7,
    )
    assert be.type_of({"confusable": 0.3}) == ("confusable", 0.3)
    with pytest.raises(ValueError):
        be.type_of({})


@pytest.mark.parametrize(
    ("p", "b"), [(0.0, 0), (0.29, 0), (0.3, 1), (0.59, 1), (0.6, 2), (0.79, 2), (0.8, 3), (1.0, 3)]
)
def test_bucket_edges(p: float, b: int) -> None:
    assert be.bucket_of(p) == b


def test_allocate_redistributes_from_small_cells() -> None:
    assert be.allocate({"a": 7, "b": 200, "c": 300}, 100) == {"a": 7, "b": 47, "c": 46}
    assert be.allocate({"a": 1, "b": 2}, 100) == {"a": 1, "b": 2}
    assert sum(be.allocate({"a": 50, "b": 50, "c": 50}, 100).values()) == 100


def test_topup_hi_adds_only_to_hi_buckets_within_capacity() -> None:
    q = be.topup_hi({0: 5, 1: 5, 2: 2, 3: 2}, {0: 50, 1: 50, 2: 30, 3: 10}, target=20)
    assert q[2] + q[3] == 20 and q[0] == 5 and q[1] == 5 and q[3] <= 10
    # доступного менше за ціль: беремо все
    q = be.topup_hi({2: 0, 3: 0}, {2: 3, 3: 4}, target=80)
    assert (q[2], q[3]) == (3, 4)


def test_split_cell_halves_and_odd_goes_by_bucket() -> None:
    hi = [s for _, s in be.split_cell(list(range(5)), hi_first_test=True)]
    lo = [s for _, s in be.split_cell(list(range(5)), hi_first_test=False)]
    assert hi.count("test") == 3 and hi.count("dev") == 2
    assert lo.count("dev") == 3 and lo.count("test") == 2


def _pool() -> list[dict]:
    rows, i = [], 0
    for t in ("explains_ab", "contrasts", "confusable"):
        for pv in (0.1, 0.4, 0.65, 0.9):
            for _ in range(60):
                rows.append(_row(i, {t: pv}))
                i += 1
    rows.append(_row(i, {"precedes_ab": 0.9}, code=True))
    return rows


def test_sample_pairs_stratified_topped_up_and_split() -> None:
    rows = _pool()
    out = be.sample_pairs(rows, random.Random(1), total=120, min_hi=50)
    assert all(not r["code_precedes"] for r in out)
    for t in ("explains", "contrasts", "confusable"):
        mine = [r for r in out if r["ptype"] == t]
        assert {r["bucket"] for r in mine} == {0, 1, 2, 3}
        hi = [r for r in mine if r["pmax"] >= 0.6]
        assert len(hi) >= 50  # досипання
        test_hi = [r for r in hi if r["split"] == "test"]
        assert len(test_hi) >= 25
    assert len({(r["a"], r["b"]) for r in out}) == len(out)
    # відтворюваність
    again = be.sample_pairs(rows, random.Random(1), total=120, min_hi=50)
    assert [(r["a"], r["split"]) for r in out] == [(r["a"], r["split"]) for r in again]


def test_sample_pairs_takes_all_when_scarce() -> None:
    rows = [_row(i, {"conflict": 0.9}) for i in range(7)] + [
        _row(100 + i, {"explains_ab": 0.1}) for i in range(500)
    ]
    out = be.sample_pairs(rows, random.Random(1), total=100, min_hi=80)
    assert sum(r["ptype"] == "conflict" for r in out) == 7


def test_code_precedes_sample_split_evenly() -> None:
    rows = [_row(i, {}, code=True) for i in range(100)] + [_row(200, {"confusable": 0.5})]
    out = be.sample_code_precedes(rows, random.Random(1), n=40)
    assert len(out) == 40
    assert sum(r["split"] == "test" for r in out) == 20
    assert all(r["ptype"] == "code_precedes" for r in out)


def test_chunked_max_40() -> None:
    parts = be.chunked(list(range(95)))
    assert [len(p) for p in parts] == [40, 40, 15]
    assert be.chunked([]) == []


def test_group_roots_and_merge_sample_forces_mixed_person() -> None:
    roots = be.group_roots([1, 2, 3, 4, 5], [(2, 3), (3, 4)])
    assert roots == {1: 1, 2: 2, 3: 2, 4: 2, 5: 5}
    decided = [((2, 3), 0.9), ((3, 4), 0.8), ((1, 5), 0.95)] + [
        ((10 + i, 100 + i), 0.9) for i in range(30)
    ]
    decided += [((200 + i, 300 + i), 0.1 + 0.01 * i) for i in range(30)]
    ids = [x for pr, _ in decided for x in pr]
    roots = be.group_roots(sorted(set(ids)), [pr for pr, p in decided if p >= 0.6])
    out = be.sample_merges(decided, {2}, roots, random.Random(1), n_merged=5, n_rejected=6)
    must = [c for c in out if c["must"]]
    assert {c["pair"] for c in must} == {(2, 3), (3, 4)}  # обов'язкові, понад ліміт не відкидаються
    assert sum(c["outcome"] == "merged" for c in out) == 5
    assert sum(c["outcome"] == "rejected" for c in out) == 6
    assert any(c["p"] >= 0.3 for c in out if c["outcome"] == "rejected")


def test_fragment_around_handles_whitespace_and_missing_quote() -> None:
    chunk = "Початок. " + "а" * 50 + " Цитата   тут\nпродовження " + "б" * 50
    frag = be.fragment_around(chunk, "цитата тут продовження", radius=10)
    assert "Цитата тут продовження" in frag and frag.startswith("…") and frag.endswith("…")
    assert be.fragment_around("коротко", "немає такої", radius=10) == "коротко"


def test_assert_blind_rejects_leaks_and_wrong_fields() -> None:
    ok = {"id": "x", "book": "b", "language": "uk", "A": {"text": "t"}, "B": {"text": "t"}}
    be.assert_blind(ok, "pairs")
    for key in ("p", "sources", "type", "split", "bucket"):
        with pytest.raises(AssertionError):
            be.assert_blind({**ok, "A": {"text": "t", key: 1}}, "pairs")
        with pytest.raises(AssertionError):
            be.assert_blind({**ok, key: 1}, "pairs")


def test_pair_tasks_blind_and_swap_consistent() -> None:
    import uuid
    from types import SimpleNamespace as NS

    u1, u2 = uuid.uuid4(), uuid.uuid4()
    by_id = {u1: NS(text="t1", quote="q1"), u2: NS(text="t2", quote="q2")}
    row = {
        **_row(0, {"explains_ab": 0.9}, code=True),
        "a": str(u1),
        "b": str(u2),
        "ptype": "code_precedes",
        "pmax": None,
        "bucket": None,
        "split": "dev",
    }
    for seed in range(8):
        tasks, keys = be.pair_tasks("history11", [dict(row)], by_id, {}, random.Random(seed))
        be.assert_blind(tasks[0], "pairs")
        # u1 — раніша; у задачі це A, якщо не було перестановки
        a_first = tasks[0]["A"]["text"] == "t1"
        assert keys[0]["swapped"] == (not a_first)
        assert keys[0]["code_dir"] == ("A->B" if a_first else "B->A")


# ── check_labels ────────────────────────────────────────────────────────────

GOOD_PAIR = {
    "explains": "A->B",
    "precedes": "unknown",
    "confusable": "no",
    "contrasts": "no",
    "conflict": "no",
    "in_book_not_in_quotes": "no",
    "note": "",
}


def _lines(*rows: dict) -> list[str]:
    return [json.dumps(r, ensure_ascii=False) for r in rows]


def test_validate_labels_ok_and_arrow_normalised() -> None:
    rep = cl.validate_labels("pairs", ["p1"], _lines({"id": "p1", **GOOD_PAIR, "explains": "A→B"}))
    assert rep.ok and not rep.missing


def test_validate_labels_reports_missing_extra_duplicate_invalid() -> None:
    lines = _lines(
        {"id": "p1", **GOOD_PAIR},
        {"id": "p1", **GOOD_PAIR},
        {"id": "p9", **GOOD_PAIR},
        {"id": "p2", **GOOD_PAIR, "conflict": "maybe"},
    ) + ["{не json", "", json.dumps({"x": 1})]
    rep = cl.validate_labels("pairs", ["p1", "p2", "p3"], lines)
    assert rep.missing == ["p3"]
    assert rep.extra == ["p9"]
    assert rep.duplicates == ["p1"]
    assert any("conflict" in m for m in rep.invalid)
    assert any("некоректний JSON" in m for m in rep.invalid)
    assert any("немає рядкового поля id" in m for m in rep.invalid)
    assert not rep.ok


def test_validate_labels_other_kinds_and_note_type() -> None:
    ok = cl.validate_labels(
        "entities",
        ["e1"],
        _lines({"id": "e1", "about": "yes", "name_ok": "no", "kind_ok": "yes", "note": ""}),
    )
    assert ok.ok
    bad = cl.validate_labels("merges", ["m1"], _lines({"id": "m1", "same": "yes", "note": None}))
    assert not bad.ok
    warn = cl.validate_labels(
        "pairs", ["p1"], _lines({"id": "p1", **GOOD_PAIR, "conflict": "yes", "contrasts": "yes"})
    )
    assert warn.ok and warn.warnings


def test_check_book_reports_missing_labels_file(tmp_path, capsys) -> None:
    (tmp_path / "tasks").mkdir()
    (tmp_path / "labels").mkdir()
    (tmp_path / "tasks" / "bk-merges-01.jsonl").write_text('{"id": "m1"}\n{"id": "m2"}\n')
    assert not cl.check_book("bk", ("merges",), tmp_path)
    assert "НЕМАЄ файлу міток" in capsys.readouterr().out
    (tmp_path / "labels" / "bk-merges-01.jsonl").write_text(
        '{"id": "m1", "same": "no", "note": ""}\n'
    )
    assert not cl.check_book("bk", ("merges",), tmp_path)
    assert "відсутні id (1): m2" in capsys.readouterr().out


def test_nocall_raises_and_replay_clients_uses_raw(monkeypatch) -> None:
    nc = be._NoCall()
    with pytest.raises(RuntimeError, match="платний виклик заборонено"):
        nc.generate("x")
    with pytest.raises(RuntimeError):
        nc.yes_no("c", ["q"])

    import al.pipeline as pipeline

    seen = {}

    def fake_make_clients(engine, run_id, config, *, raw_clients=None, dry_run=False):
        seen["raw"] = raw_clients
        return "clients"

    monkeypatch.setattr(pipeline, "make_clients", fake_make_clients)
    import al.db.session as dbs

    monkeypatch.setattr(dbs, "make_engine", lambda: "engine")
    assert be.replay_clients(object()) == "clients"
    raw = seen["raw"]
    assert raw is not None
    for part in (raw.gen, raw.dec, raw.emb):
        assert isinstance(part, be._NoCall)


def test_orient_p_follows_ab_swap() -> None:
    p = {
        "explains_ab": 0.9,
        "explains_ba": 0.1,
        "precedes_ab": 0.2,
        "precedes_ba": 0.7,
        "conflict": 0.3,
    }
    same = be.orient_p(p, swapped=False)
    assert same["explains_AB"] == 0.9 and same["explains_BA"] == 0.1 and same["conflict"] == 0.3
    sw = be.orient_p(p, swapped=True)
    assert sw["explains_AB"] == 0.1 and sw["explains_BA"] == 0.9
    assert sw["precedes_AB"] == 0.7 and sw["precedes_BA"] == 0.2
    assert not any(k.endswith(("_ab", "_ba")) for k in sw)
    assert be.orient_p({"confusable": 0.4}, True) == {"confusable": 0.4}


def test_pair_key_stores_original_and_task_orientation() -> None:
    import uuid
    from types import SimpleNamespace as NS

    u1, u2 = uuid.uuid4(), uuid.uuid4()
    by_id = {u1: NS(text="t1", quote="q1"), u2: NS(text="t2", quote="q2")}
    row = {
        **_row(0, {"explains_ab": 0.9, "explains_ba": 0.1}),
        "a": str(u1),
        "b": str(u2),
        "ptype": "explains",
        "pmax": 0.9,
        "bucket": 3,
        "split": "test",
    }
    for seed in range(8):
        tasks, keys = be.pair_tasks("history11", [dict(row)], by_id, {}, random.Random(seed))
        k = keys[0]
        assert (k["orig_a"], k["orig_b"]) == (str(u1), str(u2))
        a_is_orig_a = tasks[0]["A"]["text"] == "t1"
        # u1 пояснює u2 (v3: explains_ab = a→b); мітка «A->B» має відповідати p_task.explains_AB
        assert k["p_task"]["explains_AB"] == (0.9 if a_is_orig_a else 0.1)
        assert k["a_unit"] == (str(u1) if a_is_orig_a else str(u2))


@pytest.mark.parametrize(
    ("label", "old", "new", "want"),
    [
        ("A->B", ("u1", "u2"), ("u1", "u2"), "A->B"),
        ("A->B", ("u1", "u2"), ("u2", "u1"), "B->A"),
        ("B->A", ("u1", "u2"), ("u1", "u2"), "B->A"),
        ("B->A", ("u1", "u2"), ("u2", "u1"), "A->B"),
        ("A→B", ("u1", "u2"), ("u2", "u1"), "B->A"),
        ("none", ("u1", "u2"), ("u2", "u1"), "none"),
        ("unknown", ("u1", "u2"), ("u2", "u1"), "unknown"),
    ],
)
def test_remap_dir_through_units(label, old, new, want) -> None:
    assert be.remap_dir(label, *old, *new) == want


def test_remap_dir_rejects_other_pair() -> None:
    with pytest.raises(ValueError):
        be.remap_dir("A->B", "u1", "u2", "u1", "u3")


def _k(tid: str, a: str, b: str, split: str = "dev") -> dict:
    return {"id": tid, "kind": "pair", "a_unit": a, "b_unit": b, "split": split}


def test_split_reuse_dev_carried_test_relabelled() -> None:
    old_lab = {"id": "old-1", **GOOD_PAIR, "explains": "A->B", "precedes": "B->A", "note": "n"}
    old = {
        frozenset(("u1", "u2")): (_k("old-1", "u1", "u2"), old_lab),
        frozenset(("u7", "u8")): (_k("old-2", "u7", "u8"), {**old_lab, "id": "old-2"}),
    }
    keys = [_k("n1", "u2", "u1"), _k("n2", "u3", "u4"), _k("n3", "u7", "u8", split="test")]
    tasks = [{"id": "n1"}, {"id": "n2"}, {"id": "n3"}]
    t, k, reused, test_legacy, used = be.split_reuse(tasks, keys, old)
    # dev-збіг → перенесено; test-збіг → назад у чанки, стара мітка окремо
    assert [x["id"] for x in t] == ["n2", "n3"]
    assert [x["label_source"] for x in k] == ["legacy-brief", "brief-v2", "brief-v2"]
    assert [x["has_label_legacy"] for x in k] == [True, False, True]
    assert reused == [
        {**old_lab, "id": "n1", "explains": "B->A", "precedes": "A->B",
         "note": "[A/B refer to the old task] n"}
    ]  # fmt: skip
    assert test_legacy == [{**old_lab, "id": "n3"}]  # орієнтація та сама — без префікса
    assert used == {frozenset(("u1", "u2")), frozenset(("u7", "u8"))}
    reused_ids = {r["id"] for r in reused}
    assert all(x["id"] not in reused_ids for chunk in be.chunked(t) for x in chunk)


def test_load_old_labeled_rejects_duplicate_unit_pair(tmp_path, monkeypatch) -> None:
    (tmp_path / "labels").mkdir()
    keys = [_k("o1", "u1", "u2"), _k("o2", "u2", "u1")]
    (tmp_path / "key-bk.jsonl").write_text("".join(json.dumps(k) + "\n" for k in keys))
    (tmp_path / "labels" / "bk-pairs-01.jsonl").write_text(
        "".join(json.dumps({"id": i, **GOOD_PAIR}) + "\n" for i in ("o1", "o2"))
    )
    monkeypatch.setattr(be, "SUPERSEDED", tmp_path)
    with pytest.raises(ValueError, match="Дубль"):
        be.load_old_labeled("bk")


def test_legacy_rows_take_v3_p_and_orient_by_old_task() -> None:
    old_lab = {"id": "old-1", **GOOD_PAIR}
    old = {
        frozenset(("u1", "u2")): (_k("old-1", "u2", "u1"), old_lab),
        frozenset(("u5", "u6")): (_k("old-2", "u5", "u6"), {**old_lab, "id": "old-2"}),
    }
    links = [
        {"a": "u1", "b": "u2", "sources": ["window"], "p": {"explains_ab": 0.8, "explains_ba": 0.1},
         "code_precedes": False, "code_dir": None},
        {"a": "u5", "b": "u6", "sources": ["entity:1"], "p": {"explains_ab": 0.2},
         "code_precedes": False, "code_dir": None},
    ]  # fmt: skip
    keys, labels = be.legacy_rows(old, {frozenset(("u5", "u6"))}, links)
    assert [k["id"] for k in keys] == ["legacy-old-1"]
    k = keys[0]
    assert k["swapped"] and k["split"] == "dev" and k["label_source"] == "legacy-brief"
    assert k["p_task"]["explains_BA"] == 0.8  # u1 пояснює u2, а в старій задачі u1 — це B
    assert k["ptype"] == "explains" and k["bucket"] == 3
    assert labels == [{**old_lab, "id": "legacy-old-1"}]


def test_coverage_each_pair_once() -> None:
    assert cl.coverage(["a", "b", "c"], ["a", "b"], ["c"]) == ([], [], [])
    assert cl.coverage(["a", "b", "c"], ["a", "b"], ["b", "x"]) == (["c"], ["b"], ["x"])


def test_entities_prompt_from_file_or_flag() -> None:
    assert be.entities_prompt({"prompt": "entities@v2"}, None, "f") == "entities@v2"
    assert be.entities_prompt({}, "entities@v1", "f") == "entities@v1"
    assert be.entities_prompt({"prompt": "entities@v1"}, "entities@v1", "f") == "entities@v1"
    with pytest.raises(SystemExit, match="вкажіть --prompt"):
        be.entities_prompt({}, None, "f")
    with pytest.raises(SystemExit, match="зроблено з entities@v1"):
        be.entities_prompt({"prompt": "entities@v1"}, "entities@v2", "f")
