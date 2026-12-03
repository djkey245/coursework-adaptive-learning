"""Тести сутностей ОЗ: перевірка згадки, групування, поріг generic, злиття."""

from __future__ import annotations

import dataclasses
import uuid

from al.prompts.registry import render
from al.relations.entities import (
    Entity,
    Mention,
    MentionsOut,
    UnitMentions,
    apply_merges,
    collect_mentions,
    group_mentions,
    mark_generic,
    merge_roots,
    mixed_person,
    norm_text,
    surface_in_unit,
    units_block,
    windows_of,
)
from al.relations.units import UnitRec


def _unit(text: str) -> UnitRec:
    return UnitRec(
        id=uuid.uuid4(),
        text=text,
        quote="",
        type="fact",
        sphere_id=uuid.uuid4(),
        order=0,
        window=0,
        chapter=None,
    )


def test_surface_survives_apostrophes_quotes_case_and_nbsp() -> None:
    unit = _unit("«Мар’яна» Хрущова  вийшла заміж.")
    assert surface_in_unit('"мар\'яна" хрущова', unit)
    assert not surface_in_unit("Сталін", unit)
    assert norm_text("ʼА  Б“в”„г") == '\'а б"в""г'


def test_group_mentions_by_kind_and_name() -> None:
    a, b, c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    found = {
        a: [Mention(surface="Хрущов", name="М. Хрущов", kind="person")],
        b: [Mention(surface="Хрущова", name="м. хрущов", kind="person")],
        c: [Mention(surface="Хрущов", name="М. Хрущов", kind="place")],
    }
    ents = group_mentions(found)
    assert len(ents) == 2
    assert ents[0].kind == "person" and ents[0].unit_ids == {a, b}
    assert ents[1].kind == "place" and ents[1].unit_ids == {c}
    assert [e.id for e in ents] == [0, 1]


def _ent(i: int, n: int, kind: str = "person") -> Entity:
    return Entity(id=i, name=f"e{i}", kind=kind, unit_ids={uuid.uuid4() for _ in range(n)})  # type: ignore[arg-type]


def test_generic_threshold() -> None:
    six, five = _ent(0, 6), _ent(1, 5)
    mark_generic([six, five], n_units=100)
    assert six.generic and not five.generic


def test_merge_is_transitive_across_kinds_with_majority_kind() -> None:
    ents = [_ent(0, 1), _ent(1, 3, "place"), _ent(2, 2, "org"), _ent(3, 1, "event")]
    merged = apply_merges(ents, [(0, 1), (1, 2)])
    assert len(merged) == 2
    top = merged[0]
    assert top.id == 0 and top.name == "e1" and len(top.unit_ids) == 6
    assert top.kind == "place" and top.kinds == {"person": 1, "place": 3, "org": 2}
    assert merged[1].id == 3 and merged[1].kind == "event"
    assert len(apply_merges(ents, [(2, 3), (99, 0)])) == 3


def test_merge_kind_tie_goes_to_smallest_id() -> None:
    merged = apply_merges([_ent(4, 2, "org"), _ent(2, 2, "place")], [(4, 2)])
    assert merged[0].kind == "place"


def test_kinds_and_mixed_person() -> None:
    u1, u2, u3 = (uuid.uuid4() for _ in range(3))
    found = {
        u1: [Mention(surface="Шевченко", name="Шевченко", kind="person")],
        u2: [Mention(surface="Шевченко", name="Шевченко", kind="person")],
        u3: [Mention(surface="Шевченко", name="Шевченко", kind="org")],
    }
    a, b = group_mentions(found)
    assert a.kinds == {"person": 2} and b.kinds == {"org": 1}
    assert not mixed_person(a)
    (m,) = apply_merges([a, b], [(a.id, b.id)])
    assert m.kind == "person" and m.kinds == {"person": 2, "org": 1} and mixed_person(m)


def test_merge_name_tie_goes_to_smaller_id() -> None:
    ents = [_ent(5, 2), _ent(3, 2)]
    merged = apply_merges(ents, [(5, 3)])
    assert len(merged) == 1 and merged[0].id == 3 and merged[0].name == "e3"


def test_prompt_renders() -> None:
    for ref in ("entities@v1", "entities@v2"):
        out = render(ref, language="uk", units="1. текст — цитата")
        assert "1. текст — цитата" in out and "uk" in out


def test_prompt_v2_excludes_formulas_from_code() -> None:
    out = render("entities@v2", language="uk", units="1. x — y")
    assert "формула" not in out.split("`code`:")[1].splitlines()[0]
    assert "Формули, рівняння" in out


def test_kinds_count_pairs_shared_unit_twice() -> None:
    u = uuid.uuid4()
    a = Entity(id=0, name="a", kind="person", unit_ids={u})
    b = Entity(id=1, name="b", kind="person", unit_ids={u})
    (m,) = apply_merges([a, b], [(0, 1)])
    assert m.kinds == {"person": 2} and len(m.unit_ids) == 1


def test_merge_empty_kinds_falls_back_to_smallest_id() -> None:
    a = Entity(id=2, name="a", kind="org")
    b = Entity(id=1, name="b", kind="place")
    (m,) = apply_merges([a, b], [(1, 2)])
    assert m.kind == "place"


def test_merge_roots_min_id_and_unknown_ids_ignored() -> None:
    roots = merge_roots([5, 3, 1, 7], [(5, 3), (3, 1), (7, 99)])
    assert roots == {5: 1, 3: 1, 1: 1, 7: 7}


def test_merge_roots_match_apply_merges_ids() -> None:
    ents = [_ent(i, 1, "org") for i in range(5)]
    pairs = [(4, 2), (2, 0), (3, 1)]
    roots = merge_roots([e.id for e in ents], pairs)
    merged = apply_merges(ents, pairs)
    assert {m.id for m in merged} == set(roots.values())


def test_merged_person_takes_full_name_over_frequent_short_form() -> None:
    short = Entity(
        id=0,
        name="Хмельницький",
        kind="person",
        unit_ids={uuid.uuid4() for _ in range(5)},
        kinds={"person": 5},
    )
    full = Entity(
        id=1,
        name="Богдан Хмельницький",
        kind="person",
        unit_ids={uuid.uuid4() for _ in range(2)},
        kinds={"person": 2},
    )
    (m,) = apply_merges([short, full], [(0, 1)])
    assert m.id == 0 and m.kind == "person" and m.name == "Богдан Хмельницький"


def test_merged_non_person_keeps_most_frequent_name() -> None:
    a = Entity(
        id=0, name="ООН", kind="org", unit_ids={uuid.uuid4() for _ in range(5)}, kinds={"org": 5}
    )
    b = Entity(
        id=1,
        name="Організація Об'єднаних Націй",
        kind="org",
        unit_ids={uuid.uuid4() for _ in range(2)},
        kinds={"org": 2},
    )
    (m,) = apply_merges([a, b], [(0, 1)])
    assert m.name == "ООН"


def _wunit(text: str, window: int, quote: str = "q") -> UnitRec:
    return dataclasses.replace(_unit(text), window=window, quote=quote)


def test_windows_of_groups_by_window_in_order() -> None:
    a, b, c, d = _wunit("a", 2), _wunit("b", 0), _wunit("c", 2), _wunit("d", 1)
    wins = windows_of([a, b, c, d])
    assert wins == [[b], [d], [a, c]]


def test_units_block_numbers_from_one() -> None:
    win = [_wunit("A", 0, "qa"), _wunit("B", 0, "qb")]
    assert units_block(win) == "1. A — qa\n2. B — qb"


def _out(*entries: tuple[int, list[Mention]]) -> MentionsOut:
    return MentionsOut(units=[UnitMentions(unit=n, mentions=ms) for n, ms in entries])


def test_collect_mentions_rejects_bad_unit() -> None:
    win = [_wunit("Хмельницький тут", 0), _wunit("Січ тут", 0)]
    m = Mention(surface="Хмельницький", name="Хмельницький", kind="person")
    ok = Mention(surface="Січ", name="Січ", kind="org")
    accepted, rejected = collect_mentions(win, _out((0, [m]), (3, [m]), (2, [ok])))
    assert [r["reason"] for r in rejected] == ["bad_unit", "bad_unit"]
    assert [r["unit"] for r in rejected] == [0, 3]
    assert accepted == {win[1].id: [ok]}


def test_collect_mentions_surface_not_in_text() -> None:
    win = [_wunit("Просто текст", 0, quote="Хмельницький")]
    m = Mention(surface="Хмельницький", name="Хмельницький", kind="person")
    accepted, rejected = collect_mentions(win, _out((1, [m])))
    assert accepted == {}
    assert rejected == [{"unit": 1, "surface": "Хмельницький", "reason": "surface_not_found"}]


def test_collect_mentions_dedup_and_repeat_unit() -> None:
    win = [_wunit("Хмельницький і Січ", 0)]
    m = Mention(surface="Хмельницький", name="Хмельницький", kind="person")
    dup = Mention(surface="ХМЕЛЬНИЦЬКИЙ", name="хмельницький", kind="person")
    other = Mention(surface="Січ", name="Січ", kind="org")
    accepted, rejected = collect_mentions(win, _out((1, [m, dup]), (1, [other])))
    assert rejected == []
    assert accepted == {win[0].id: [m, other]}


def test_collect_mentions_empty_name() -> None:
    win = [_wunit("Хмельницький", 0)]
    m = Mention(surface="Хмельницький", name="  ", kind="person")
    accepted, rejected = collect_mentions(win, _out((1, [m])))
    assert accepted == {}
    assert rejected[0]["reason"] == "empty_name"
