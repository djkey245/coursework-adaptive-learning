"""Навички запуску й прогрес навичок у роадмапі (спека B2 частина 2, §4.1)."""

from __future__ import annotations

from collections.abc import Collection
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from al.db.models import Skill, SkillSphere, Sphere
from al.roadmap.model import SkillProgress

PROGRESS_DIGITS = 4


class SkillInfo(BaseModel):
    id: UUID
    ordinal: int
    name: str
    description: str
    sphere_ids: list[UUID]


def load_skills(session: Session, run_id: UUID) -> list[SkillInfo]:
    """Навички запуску за `ordinal`; склад — лише канонічні сфери (без злитих і відхилених)."""
    skills = (
        session.execute(select(Skill).where(Skill.run_id == run_id).order_by(Skill.ordinal))
        .scalars()
        .all()
    )
    if not skills:
        return []
    links = session.execute(
        select(SkillSphere.skill_id, SkillSphere.sphere_id)
        .join(Sphere, Sphere.id == SkillSphere.sphere_id)
        .where(
            SkillSphere.skill_id.in_([s.id for s in skills]),
            Sphere.merged_into.is_(None),
            Sphere.status != "rejected",
        )
        .order_by(Sphere.book_order)
    ).all()
    by_skill: dict[UUID, list[UUID]] = {s.id: [] for s in skills}
    for skill_id, sphere_id in links:
        by_skill[skill_id].append(sphere_id)
    return [
        SkillInfo(
            id=s.id,
            ordinal=s.ordinal,
            name=s.name,
            description=s.description,
            sphere_ids=by_skill[s.id],
        )
        for s in skills
    ]


def skill_progress(
    skills: list[SkillInfo], known: Collection[UUID], plan_ids: Collection[UUID]
) -> list[SkillProgress]:
    """Частка засвоєного складу навички «зараз» і «після плану»; лише навички, яких торкається план."""
    known_set, plan_set = set(known), set(plan_ids)
    result: list[SkillProgress] = []
    for sk in sorted(skills, key=lambda s: s.ordinal):
        members = set(sk.sphere_ids)
        if not members or not members & plan_set:
            continue
        result.append(
            SkillProgress(
                skill_id=sk.id,
                now=round(len(members & known_set) / len(members), PROGRESS_DIGITS),
                after=round(len(members & (known_set | plan_set)) / len(members), PROGRESS_DIGITS),
            )
        )
    return result
