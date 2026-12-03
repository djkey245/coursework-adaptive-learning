"""Прогрес навичок: частка засвоєного «зараз» і «після плану» (спека B2 частина 2, §4.1)."""

from __future__ import annotations

import uuid

from al.roadmap.skills import SkillInfo, skill_progress


def _skill(ordinal: int, spheres: list[uuid.UUID]) -> SkillInfo:
    return SkillInfo(
        id=uuid.uuid4(),
        ordinal=ordinal,
        name=f"Навичка {ordinal}",
        description="Опис",
        sphere_ids=spheres,
    )


def test_skill_progress_now_after() -> None:
    a, b, c, d, x = (uuid.uuid4() for _ in range(5))
    touched = _skill(0, [a, b, c, d])
    untouched = _skill(1, [x])
    res = skill_progress([untouched, touched], known={a}, plan_ids={b})
    assert len(res) == 1
    assert res[0].skill_id == touched.id
    assert res[0].now == 0.25
    assert res[0].after == 0.5


def test_skill_progress_ordered_by_ordinal_and_rounded() -> None:
    ids = [uuid.uuid4() for _ in range(3)]
    s1 = _skill(1, ids)
    s0 = _skill(0, ids)
    res = skill_progress([s1, s0], known={ids[0]}, plan_ids={ids[1]})
    assert [r.skill_id for r in res] == [s0.id, s1.id]
    assert res[0].now == 0.3333
    assert res[0].after == 0.6667


def test_skill_progress_empty_skill_ignored() -> None:
    assert skill_progress([_skill(0, [])], known=set(), plan_ids=set()) == []
