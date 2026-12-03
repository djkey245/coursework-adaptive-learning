import importlib.util
import sys
import uuid
from pathlib import Path

import pytest

from al.relations.candidates import Job
from al.relations.entities import Entity
from al.relations.units import UnitRec

_DIR = Path(__file__).resolve().parents[4] / "research/experiments/11-zviazky-oz"
sys.path.insert(0, str(_DIR))
_spec = importlib.util.spec_from_file_location("exp11_relate", _DIR / "relate.py")
relate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(relate)

S1, S2 = uuid.uuid4(), uuid.uuid4()


def _u(order: int, text: str, sphere: uuid.UUID = S1, type_: str = "fact") -> UnitRec:
    return UnitRec(
        id=uuid.UUID(int=order + 1),
        text=text,
        quote="q",
        type=type_,
        sphere_id=sphere,
        order=order,
        window=0,
        chapter=None,
    )


def test_code_precedes_union_over_entities_skips_generic() -> None:
    a = _u(0, "У 1941 році почалась війна.")
    b = _u(1, "У 1945 році вона закінчилась.")
    c = _u(2, "У 1991 році розпався СРСР.")
    e1 = Entity(id=0, name="війна", kind="event", unit_ids={a.id, b.id})
    e2 = Entity(id=1, name="СРСР", kind="org", unit_ids={b.id, c.id})
    generic = Entity(id=2, name="Україна", kind="place", unit_ids={a.id, c.id}, generic=True)
    got = relate.code_precedes_pairs([a, b, c], [e1, e2, generic])
    assert got == {(a.id, b.id): (a.id, b.id), (b.id, c.id): (b.id, c.id)}


def test_code_precedes_key_in_book_order_with_direction() -> None:
    later = _u(0, "У 1945 році кінець.")
    earlier = _u(1, "У 1941 році початок.")
    e = Entity(id=0, name="війна", kind="event", unit_ids={later.id, earlier.id})
    got = relate.code_precedes_pairs([later, earlier], [e])
    assert got == {(later.id, earlier.id): (earlier.id, later.id)}


def test_neighbours_other_sphere_only_top_k() -> None:
    units = [_u(0, "a", S1), _u(1, "b", S1), _u(2, "c", S2), _u(3, "d", S2)]
    vecs = [[1, 0], [0.9, 0.1], [0.8, 0.2], [0, 1]]
    nb = relate.neighbours_by_embedding(units, vecs, 1)
    assert nb[units[0].id] == [units[2].id]
    assert nb[units[2].id] == [units[1].id]
    nb2 = relate.neighbours_by_embedding(units, vecs, 5)
    assert all(len(v) == 2 for v in nb2.values())


def test_entities_from_json() -> None:
    uid = uuid.uuid4()
    data = {
        "entities": [
            {
                "id": 3,
                "name": "X",
                "kind": "org",
                "kinds": {"org": 1},
                "generic": True,
                "mixed_person": False,
                "unit_ids": [str(uid)],
            }
        ]
    }
    (e,) = relate.entities_from_json(data)
    assert e.id == 3 and e.generic and e.unit_ids == {uid}


def test_load_entities_missing_file(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(relate, "OUT", tmp_path)
    with pytest.raises(SystemExit, match="entities.py thinkpython"):
        relate.load_entities("thinkpython")


def _job(key: str, units: list[UnitRec], qs: list) -> Job:
    return Job(key=key, units=units, questions=qs)


def test_link_rows_assembles_p_sources_code_and_dates() -> None:
    a = _u(0, "У 1941 році почалась війна.")
    b = _u(1, "У 1945 році вона закінчилась.")
    c = _u(2, "Пояснення.", type_="concept")
    by_id = {u.id: u for u in (a, b, c)}
    p_ab, p_bc = (a.id, b.id), (b.id, c.id)
    jobs = [
        _job("entity:0", [a, b], [(p_ab, "explains_ab", "t"), (p_ab, "explains_ba", "t")]),
        _job("window:0", [b, c], [(p_bc, "contrasts", "t")]),
        _job("entity:0#1-1", [a, b], [(p_ab, "contrasts", "t")]),
    ]
    pairs = {p_ab: {"entity:0", "window"}, p_bc: {"window"}}
    code = {p_ab: (a.id, b.id)}
    rows = relate.link_rows(jobs, [[0.9, 0.1], [0.2], [0.3]], pairs, code, by_id)
    assert [r["a"] for r in rows] == [str(a.id), str(b.id)]
    r0, r1 = rows
    assert r0["p"] == {"explains_ab": 0.9, "explains_ba": 0.1, "contrasts": 0.3}
    assert r0["sources"] == ["entity:0", "window"]
    assert r0["code_precedes"] is True and r0["code_dir"] == "ab"
    assert r0["date_a"] == (1941, 0, 0) and r0["date_b"] == (1945, 0, 0)
    assert r1["code_precedes"] is False and r1["code_dir"] is None
    assert r1["date_a"] == (1945, 0, 0) and r1["date_b"] is None  # c — не факт


def test_link_rows_answer_count_mismatch() -> None:
    a, b = _u(0, "x"), _u(1, "y")
    job = _job("window:0", [a, b], [((a.id, b.id), "contrasts", "t")])
    with pytest.raises(ValueError):
        relate.link_rows([job], [[0.1, 0.2]], {(a.id, b.id): {"window"}}, {}, {a.id: a, b.id: b})


def test_max_window_tokens_sliding_60s() -> None:
    rows = [(0.0, 100), (30.0, 200), (59.0, 50), (61.0, 400), (200.0, 10)]
    assert relate.max_window_tokens(rows) == 650  # на t=61 у вікні 30, 59, 61
    assert relate.max_window_tokens([]) == 0


def test_job_stats_by_source_and_cost() -> None:
    a, b = _u(0, "x"), _u(1, "y")
    q = [((a.id, b.id), "contrasts", "Чи ОЗ [1] протиставляється ОЗ [2]?")]
    jobs = [
        _job("entity:1", [a, b], q),
        _job("window:0#0-1", [a, b], q),
        _job("embed:0", [a, b], q),
    ]
    st = relate.job_stats(jobs, 1.0)
    assert st["entity"]["jobs"] == st["window"]["jobs"] == st["embed"]["jobs"] == 1
    assert st["all"]["jobs"] == 3 and st["all"]["questions"] == 3
    assert st["all"]["cost_usd"] == pytest.approx(st["all"]["tokens"] / 1e6)


def test_source_counts() -> None:
    p1, p2 = (uuid.uuid4(), uuid.uuid4()), (uuid.uuid4(), uuid.uuid4())
    c = relate.source_counts({p1: {"entity:1", "entity:2", "window"}, p2: {"embed"}})
    assert c == {"entity": 1, "window": 1, "embed": 1, "unique": 2}


def test_link_rows_duplicate_question_raises() -> None:
    a, b = _u(0, "x"), _u(1, "y")
    pair = (a.id, b.id)
    jobs = [
        _job("window:0", [a, b], [(pair, "contrasts", "t")]),
        _job("window:0#1", [a, b], [(pair, "contrasts", "t")]),
    ]
    with pytest.raises(ValueError, match="Дубль"):
        relate.link_rows(jobs, [[0.1], [0.2]], {pair: {"window"}}, {}, {a.id: a, b.id: b})


def test_run_without_yes_makes_no_decision_calls(monkeypatch, tmp_path) -> None:
    units = [_u(0, "x"), _u(1, "y", S2)]

    class Sess:
        def close(self) -> None:
            pass

    class Dec:
        def yes_no(self, *a, **k):
            raise AssertionError("платний виклик без --yes")

    class Emb:
        def embed(self, texts, **k):
            return [[1.0, 0.0], [0.9, 0.1]][: len(texts)]

    class Cl:
        emb = Emb()

        def decision_for(self, model):
            return Dec()

    class Price:
        input = 1.0

    class Cfg:
        prices = {relate.DEC_MODEL: Price()}

    monkeypatch.setattr(relate, "OUT", tmp_path)
    monkeypatch.setattr(relate, "open_run", lambda book: (Sess(), None, Cfg(), units))
    monkeypatch.setattr(relate, "clients", lambda cfg: Cl())
    monkeypatch.setattr(relate, "load_entities", lambda book: [])
    relate.run("history11", confirmed=False)
    assert (tmp_path / "relate-history11.json").exists()
    assert not (tmp_path / "links-history11.jsonl").exists()
