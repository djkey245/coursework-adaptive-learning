"""Тести злиття сутностей: суворе правило для осіб, кандидати, контекст питання."""

from __future__ import annotations

import math
import uuid

from al.relations.entities import Entity
from al.relations.merge import (
    cosine_pairs,
    merge_candidates,
    merge_context,
    merge_question,
    person_merges,
    same_name_pairs,
)
from al.relations.units import UnitRec

MERGE_HEADER_V2 = (
    "Відповідай лише за тим, що прямо сказано в наведених текстах.\n"
    "Це та сама сутність, якщо це повна й коротка назва, скорочення, інший відмінок чи написання, "
    "колишня й нинішня назва (перейменування) або те саме з різними мітками типу.\n"
    "Це різні сутності, якщо одна — конкретний варіант, версія, екземпляр чи виклик, а інша — "
    "загальне поняття (мова й її версія, клас і загальна структура даних, виклик з різними "
    "аргументами); окрема особа й група (подружжя, брати); людина й твір, заклад чи фільм, "
    "названі на її честь; однойменні установи різних епох чи держав."
)


def _ent(i: int, name: str, kind: str = "person") -> Entity:
    return Entity(id=i, name=name, kind=kind)  # type: ignore[arg-type]


def _unit(text: str, order: int) -> UnitRec:
    return UnitRec(
        id=uuid.uuid4(),
        text=text,
        quote="",
        type="fact",
        sphere_id=uuid.uuid4(),
        order=order,
        window=0,
        chapter=None,
    )


def test_person_merges_short_form_unique() -> None:
    ents = [_ent(0, "Богдан Хмельницький"), _ent(1, "Хмельницький")]
    assert person_merges(ents) == [(0, 1)]


def test_person_merges_ambiguous_short_form() -> None:
    ents = [
        _ent(0, "Богдан Хмельницький"),
        _ent(1, "Хмельницький"),
        _ent(2, "Юрій Хмельницький"),
    ]
    assert person_merges(ents) == []


def test_person_merges_different_people() -> None:
    ents = [_ent(0, "Іван Мазепа"), _ent(1, "Іван Франко")]
    assert person_merges(ents) == []


def test_person_merges_ignores_non_persons() -> None:
    ents = [_ent(0, "Богдан Хмельницький"), _ent(1, "Хмельницький", "place")]
    assert person_merges(ents) == []


def test_same_name_pairs_different_kind_only() -> None:
    ents = [_ent(0, "СРСР", "org"), _ent(1, "срср", "place"), _ent(2, "Київ", "place")]
    assert same_name_pairs(ents) == {(0, 1)}


def test_merge_candidates_excludes_persons() -> None:
    ents = [
        _ent(0, "Тарас Шевченко", "person"),
        _ent(1, "Тарас Шевченко", "org"),
        _ent(2, "СРСР", "org"),
        _ent(3, "СРСР", "place"),
        _ent(4, "Іван Мазепа", "person"),
        _ent(5, "Іван Франко", "person"),
    ]
    vecs = [
        [1.0, 0.0, 0.0],
        [0.0, 1.0, 0.0],
        [0.0, 0.0, 1.0],
        [0.0, 0.0, -1.0],
        [1.0, 1.0, 1.0],
        [1.0, 1.0, 0.99],
    ]
    pairs = merge_candidates(ents, vecs, min_cos=0.85, top=3)
    assert (0, 1) not in pairs
    assert (2, 3) in pairs
    assert (4, 5) not in pairs
    assert all(ents[a].kind != "person" and ents[b].kind != "person" for a, b in pairs)
    assert pairs == sorted(set(pairs))


def test_cosine_pairs_threshold_and_top() -> None:
    def at(deg: float) -> list[float]:
        r = math.radians(deg)
        return [math.cos(r), math.sin(r)]

    # Кути між векторами: 0–1 і 2–3 — 10° (cos≈0.985), 1–2 — 15° (≈0.966),
    # 0–2 і 1–3 — 25° (≈0.906), 0–3 — 35° (≈0.819), до 4 — ≥ 55°.
    ents = [_ent(i, f"e{i}", "concept") for i in range(5)]
    vecs = [at(0), at(10), at(25), at(35), at(90)]
    narrow = cosine_pairs(ents, vecs, min_cos=0.9, top=1)
    # top=1: кожна сутність бере лише найближчого сусіда, хоча в 1 і 2 їх більше.
    assert narrow == [(0, 1), (2, 3)]
    wide = cosine_pairs(ents, vecs, min_cos=0.9, top=3)
    assert wide == [(0, 1), (0, 2), (1, 2), (1, 3), (2, 3)]
    assert (0, 3) not in cosine_pairs(ents, vecs, min_cos=0.85, top=3)


def test_merge_context_header() -> None:
    units = [_unit(f"ОЗ {n}", order=n) for n in range(6)]
    by_id = {u.id: u for u in units}
    a = Entity(id=0, name="СРСР", kind="org", unit_ids={u.id for u in units[:5]})
    b = Entity(id=1, name="Радянський Союз", kind="place", unit_ids={units[5].id})
    ctx = merge_context(a, b, by_id, context_units=3)
    assert ctx.startswith(MERGE_HEADER_V2 + "\n")
    assert "Порівнюються сутності «СРСР» і «Радянський Союз»." in ctx
    assert "Згадки «СРСР» (org 5):" in ctx
    a_lines = [line for line in ctx.splitlines() if line.startswith("- ОЗ ")]
    # Перші 3 ОЗ сутності «СРСР» за порядком у книзі + 1 ОЗ «Радянський Союз».
    assert a_lines == ["- ОЗ 0", "- ОЗ 1", "- ОЗ 2", "- ОЗ 5"]


def test_merge_question() -> None:
    a = _ent(0, "СРСР", "org")
    b = _ent(1, "Радянський Союз", "place")
    assert merge_question(a, b) == "Чи «СРСР» (org) і «Радянський Союз» (place) — та сама сутність?"
