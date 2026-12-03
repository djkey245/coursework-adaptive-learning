"""Тести схеми сутностей і зв'язків між ОЗ (ADR-0010): entities, unit_entities, unit_links."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from al.db.models import Book, BookEntity, PipelineRun, Sphere, Unit, UnitEntity, UnitLink


def _seed_run_with_units(session: Session) -> tuple[PipelineRun, Unit, Unit]:
    """Створює книгу, прогін, сферу й дві ОЗ."""
    book = Book(
        title="Історія",
        source_path="/tmp/entities.pdf",
        source_sha256=f"entities-{uuid.uuid4().hex}",
        format="pdf",
        language="uk",
    )
    session.add(book)
    session.flush()
    run = PipelineRun(book_id=book.id, config={}, config_hash="h", status="done")
    session.add(run)
    session.flush()
    sphere = Sphere(run_id=run.id, name="Козаччина", description="d", language="uk", book_order=0)
    session.add(sphere)
    session.flush()
    u1 = Unit(
        run_id=run.id,
        sphere_id=sphere.id,
        type="fact",
        text="У 1648 році почалося повстання.",
        language="uk",
        quote="1648",
    )
    u2 = Unit(
        run_id=run.id,
        sphere_id=sphere.id,
        type="fact",
        text="У 1654 році відбулася Переяславська рада.",
        language="uk",
        quote="1654",
    )
    session.add_all([u1, u2])
    session.flush()
    return run, u1, u2


def test_entities_tables_roundtrip(clean_db: Engine) -> None:
    with Session(clean_db, expire_on_commit=False) as session:
        run, u1, u2 = _seed_run_with_units(session)
        entity = BookEntity(
            run_id=run.id,
            name="Богдан Хмельницький",
            kind="person",
            kinds={"person": 2},
            generic=False,
            n_units=2,
        )
        session.add(entity)
        session.flush()
        ue1 = UnitEntity(
            run_id=run.id,
            unit_id=u1.id,
            entity_id=entity.id,
            name="Богдан Хмельницький",
            kind="person",
            surface="Хмельницький",
        )
        ue2 = UnitEntity(
            run_id=run.id,
            unit_id=u2.id,
            entity_id=entity.id,
            name="Б. Хмельницький",
            kind="person",
            surface="гетьман",
        )
        link = UnitLink(
            run_id=run.id,
            src_unit_id=u1.id,
            dst_unit_id=u2.id,
            type="precedes",
            source="dates",
            evidence={"src_year": 1648, "dst_year": 1654},
        )
        session.add_all([ue1, ue2, link])
        session.commit()
        run_id, u1_id, u2_id, entity_id = run.id, u1.id, u2.id, entity.id

    with Session(clean_db) as session:
        got = session.scalars(select(BookEntity).where(BookEntity.run_id == run_id)).one()
        assert got.name == "Богдан Хмельницький"
        assert got.kind == "person"
        assert got.kinds == {"person": 2}
        assert got.generic is False
        assert got.n_units == 2

        mentions = session.scalars(select(UnitEntity).where(UnitEntity.run_id == run_id)).all()
        assert {m.unit_id for m in mentions} == {u1_id, u2_id}
        assert all(m.entity_id == entity_id for m in mentions)

        got_link = session.scalars(select(UnitLink).where(UnitLink.run_id == run_id)).one()
        assert (got_link.src_unit_id, got_link.dst_unit_id) == (u1_id, u2_id)
        assert got_link.type == "precedes"
        assert got_link.source == "dates"
        assert got_link.evidence == {"src_year": 1648, "dst_year": 1654}

        # Видалення ОЗ каскадно видаляє її згадки й зв'язки.
        session.delete(session.get(Unit, u1_id))
        session.commit()

    with Session(clean_db) as session:
        mentions = session.scalars(select(UnitEntity).where(UnitEntity.run_id == run_id)).all()
        assert [m.unit_id for m in mentions] == [u2_id]
        assert session.scalars(select(UnitLink).where(UnitLink.run_id == run_id)).all() == []

        # Видалення сутності лишає згадку, але обнуляє entity_id.
        session.delete(session.get(BookEntity, entity_id))
        session.commit()

    with Session(clean_db) as session:
        mention = session.scalars(select(UnitEntity).where(UnitEntity.run_id == run_id)).one()
        assert mention.entity_id is None
        assert mention.unit_id == u2_id


def test_unit_link_type_check(clean_db: Engine) -> None:
    with Session(clean_db) as session:
        run, u1, u2 = _seed_run_with_units(session)
        session.add(
            UnitLink(
                run_id=run.id,
                src_unit_id=u1.id,
                dst_unit_id=u2.id,
                type="explains",
                source="dates",
                evidence={},
            )
        )
        with pytest.raises(IntegrityError):
            session.flush()


def test_unit_link_unique_per_run_pair_type(clean_db: Engine) -> None:
    with Session(clean_db) as session:
        run, u1, u2 = _seed_run_with_units(session)
        for _ in range(2):
            session.add(
                UnitLink(
                    run_id=run.id,
                    src_unit_id=u1.id,
                    dst_unit_id=u2.id,
                    type="precedes",
                    source="dates",
                    evidence={},
                )
            )
        with pytest.raises(IntegrityError):
            session.flush()


def test_book_entity_kind_check(clean_db: Engine) -> None:
    with Session(clean_db) as session:
        run, _, _ = _seed_run_with_units(session)
        session.add(
            BookEntity(run_id=run.id, name="X", kind="animal", kinds={}, generic=False, n_units=1)
        )
        with pytest.raises(IntegrityError):
            session.flush()
