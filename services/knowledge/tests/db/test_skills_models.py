"""Тести моделей навичок і очікуваної тривалості запуску (міграція 0007)."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from al.db.models import Book, PipelineRun, Skill, SkillSphere, Sphere


def _run_with_spheres(session: Session) -> tuple[PipelineRun, list[Sphere]]:
    book = Book(
        title="Тест",
        source_path="/tmp/test.pdf",
        source_sha256=uuid.uuid4().hex,
        format="pdf",
        language="uk",
    )
    session.add(book)
    session.flush()
    run = PipelineRun(book_id=book.id, config={}, config_hash="abc", expected_seconds=12.5)
    session.add(run)
    session.flush()
    spheres = [
        Sphere(run_id=run.id, name=f"S{i}", description="d", language="uk", book_order=i)
        for i in range(2)
    ]
    session.add_all(spheres)
    session.flush()
    return run, spheres


def test_skill_roundtrip(db_session: Session) -> None:
    run, spheres = _run_with_spheres(db_session)
    skill = Skill(
        run_id=run.id,
        ordinal=0,
        name="Навичка",
        description="Опис",
        model="gemini",
        prompt="Промпт",
    )
    db_session.add(skill)
    db_session.flush()
    db_session.add_all([SkillSphere(skill_id=skill.id, sphere_id=s.id) for s in spheres])
    db_session.flush()

    db_session.expire_all()
    assert db_session.get(PipelineRun, run.id).expected_seconds == 12.5
    links = db_session.execute(select(SkillSphere).where(SkillSphere.skill_id == skill.id))
    assert len(links.scalars().all()) == 2

    db_session.delete(db_session.get(PipelineRun, run.id))
    db_session.flush()
    db_session.expire_all()
    assert db_session.execute(select(Skill)).scalars().all() == []
    assert db_session.execute(select(SkillSphere)).scalars().all() == []
