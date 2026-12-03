import uuid

import pytest

from al.llm.gemini import estimate_decision_tokens
from al.relations.candidates import (
    build_jobs,
    candidate_pairs,
    job_context,
    question_text,
)
from al.relations.entities import Entity
from al.relations.units import UnitRec

SPHERE_A = uuid.uuid4()
SPHERE_B = uuid.uuid4()


def mk(
    order: int,
    window: int = 0,
    sphere: uuid.UUID = SPHERE_A,
    chapter=None,
    type_: str = "fact",
    text: str | None = None,
) -> UnitRec:
    return UnitRec(
        id=uuid.uuid4(),
        text=f"ОЗ {order}" if text is None else text,
        quote=f"цитата {order}",
        type=type_,
        sphere_id=sphere,
        order=order,
        window=window,
        chapter=chapter,
    )


def test_pair_from_entity_and_window_is_one_candidate():
    a, b = mk(1), mk(2)
    ent = Entity(id=7, name="X", kind="concept", unit_ids={a.id, b.id})
    pairs = candidate_pairs([b, a], [ent], {})
    assert pairs == {(a.id, b.id): {"entity:7", "window"}}
    assert (b.id, a.id) not in pairs


def test_generic_entity_gives_no_pairs():
    a, b = mk(1, window=0), mk(2, window=1)
    ent = Entity(id=1, name="X", kind="concept", unit_ids={a.id, b.id}, generic=True)
    assert candidate_pairs([a, b], [ent], {}) == {}


def test_embed_neighbours_only_across_spheres():
    a, b, c = mk(1, 0, SPHERE_A), mk(2, 1, SPHERE_B), mk(3, 2, SPHERE_A)
    pairs = candidate_pairs([a, b, c], [], {a.id: [b.id, c.id], b.id: [a.id]})
    assert pairs == {(a.id, b.id): {"embed"}}


def test_window_dist():
    us = [mk(i) for i in range(6)]
    pairs = candidate_pairs(us, [], {}, window_dist=2)
    assert (us[0].id, us[2].id) in pairs
    assert (us[0].id, us[3].id) not in pairs


def test_big_entity_is_split_and_every_pair_asked_once():
    us = [mk(i) for i in range(60)]
    ent = Entity(id=1, name="X", kind="concept", unit_ids={u.id for u in us})
    pairs = candidate_pairs(us, [ent], {})
    ent_pairs = {p for p, s in pairs.items() if "entity:1" in s}
    assert len(ent_pairs) == 1770
    code = {(us[0].id, us[1].id)}
    jobs = build_jobs(us, [ent], pairs, code, max_questions=1000)
    assert len(jobs) > 1
    seen = []
    for j in jobs:
        assert 0 < len(j.questions) <= 1000
        seen.extend((p, q) for p, q, _ in j.questions)
    assert len(seen) == len(set(seen))
    assert {p for p, _ in seen} == set(pairs)
    assert not any(p in code and q.startswith("precedes") for p, q in seen)
    assert all(q != "confusable" for _, q in seen)


def test_confusable_only_for_embed_and_embed_group_key():
    a = mk(1, 0, SPHERE_A, text="Поняття альфа")
    b = mk(2, 5, SPHERE_B, text="Поняття бета")
    pairs = {(a.id, b.id): {"embed"}}
    (job,) = build_jobs([a, b], [], pairs, set())
    assert job.key == "embed:0"
    assert [q for _, q, _ in job.questions] == ["confusable"]


def test_embed_same_type_and_numeric_conflict():
    # Різні типи без цифр -> жодного питання (група пропускається)
    a1 = mk(1, 0, SPHERE_A, type_="fact", text="Подія альфа")
    b1 = mk(2, 0, SPHERE_B, type_="concept", text="Поняття бета")
    assert build_jobs([a1, b1], [], {(a1.id, b1.id): {"embed"}}, set()) == []

    # Різні типи з цифрами в обох -> лише conflict
    a2 = mk(3, 1, SPHERE_A, type_="fact", text="У 1950 році було 70 театрів")
    b2 = mk(4, 1, SPHERE_B, type_="concept", text="У 1950 році налічувалося 80 театрів")
    (j2,) = build_jobs([a2, b2], [], {(a2.id, b2.id): {"embed"}}, set())
    assert [q for _, q, _ in j2.questions] == ["conflict"]

    # Однаковий тип з цифрами в обох -> confusable і conflict
    a3 = mk(5, 2, SPHERE_A, type_="fact", text="У 1950 році було 70 театрів")
    b3 = mk(6, 2, SPHERE_B, type_="fact", text="У 1950 році налічувалося 80 театрів")
    (j3,) = build_jobs([a3, b3], [], {(a3.id, b3.id): {"embed"}}, set())
    assert [q for _, q, _ in j3.questions] == ["confusable", "conflict"]


def test_mixed_embed_and_window_keeps_all_questions():
    a, b = mk(1, 0, SPHERE_A), mk(2, 0, SPHERE_B)
    pairs = {(a.id, b.id): {"embed", "window"}}
    (job,) = build_jobs([a, b], [], pairs, set())
    assert job.key == "window:0"
    assert len(job.questions) == 7
    assert "confusable" in {q for _, q, _ in job.questions}


def test_smallest_entity_wins_and_window_fallback():
    a, b, c = mk(1), mk(2), mk(3)
    e5 = Entity(id=5, name="p", kind="concept", unit_ids={a.id, b.id})
    e2 = Entity(id=2, name="q", kind="concept", unit_ids={a.id, b.id})
    pairs = {
        (a.id, b.id): {"entity:5", "entity:2", "window"},
        (b.id, c.id): {"window"},
    }
    jobs = {j.key: j for j in build_jobs([a, b, c], [e5, e2], pairs, set())}
    assert set(jobs) == {"entity:2", "window:0"}


def test_question_mentions_both_numbers():
    t = question_text("explains_ab", 2, 5)
    assert "[2]" in t and "[5]" in t
    assert t.index("[2]") < t.index("[5]")
    assert "прямо сказано" not in t
    t_ba = question_text("explains_ba", 2, 5)
    assert t_ba.index("[5]") < t_ba.index("[2]")
    assert "не дублікат" in question_text("confusable", 2, 5)


def test_context_numbering_matches_questions():
    a, b = mk(1), mk(2)
    (job,) = build_jobs([a, b], [], {(a.id, b.id): {"window"}}, set())
    ctx = job_context(job)
    assert "прямо сказано" in ctx.splitlines()[0]
    assert "[1] ОЗ 1\n    Цитата: цитата 1" in ctx
    assert "[2] ОЗ 2" in ctx
    assert all("[1]" in t and "[2]" in t for _, _, t in job.questions)


def _tokens(job) -> int:
    qs = {f"q_{n}": {"instructions": t} for n, (_, _, t) in enumerate(job.questions)}
    return estimate_decision_tokens(job_context(job), qs)


def _entity_setup(n: int, chapters=None):
    us = [mk(i, chapter=(chapters[i] if chapters else None)) for i in range(n)]
    ent = Entity(id=1, name="X", kind="concept", unit_ids={u.id for u in us})
    return us, ent, candidate_pairs(us, [ent], {}, window_dist=n)


def test_token_limit_split_covers_exactly_once():
    us, ent, pairs = _entity_setup(12)
    (whole,) = build_jobs(us, [ent], pairs, set())
    limit = _tokens(whole) // 3
    jobs = build_jobs(us, [ent], pairs, set(), max_ctx_tokens=limit)
    assert len(jobs) > 1
    seen = [(p, q) for j in jobs for p, q, _ in j.questions]
    assert all(_tokens(j) <= limit for j in jobs)
    assert len(seen) == len(set(seen))
    assert {p for p, _ in seen} == set(pairs)
    assert len(seen) == len(pairs) * 6


def test_split_job_units_only_those_in_questions():
    us, ent, pairs = _entity_setup(12)
    jobs = build_jobs(us, [ent], pairs, set(), max_questions=100)
    for j in jobs:
        used = {u for p, _, _ in j.questions for u in p}
        assert {u.id for u in j.units} == used


def test_split_by_chapter_first():
    c1, c2 = uuid.uuid4(), uuid.uuid4()
    us, ent, pairs = _entity_setup(6, [c1, c1, c2, c2, c2, c2])
    jobs = {j.key: j for j in build_jobs(us, [ent], pairs, set(), max_questions=60)}
    assert set(jobs) == {"entity:1#0-0", "entity:1#0-1", "entity:1#1-1"}
    assert {u.chapter for u in jobs["entity:1#0-0"].units} == {c1}
    assert len(jobs["entity:1#0-0"].units) == 2


def test_impossible_limit_raises():
    us, ent, pairs = _entity_setup(4)
    with pytest.raises(ValueError, match="неможливо поділити"):
        build_jobs(us, [ent], pairs, set(), max_ctx_tokens=10)
