"""Тести схеми knowledge, обмежень CHECK, векторів та FTS."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.orm import Session

from al.db.fts import detect_fts_config
from al.db.models import Book, Chunk, DocNode, PipelineRun, Sphere, WorkerHeartbeat


def test_upgrade_creates_tables(db_session: Session) -> None:
    tables = set(
        db_session.execute(
            text(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'knowledge'"
            )
        )
        .scalars()
        .all()
    )
    expected = {
        "alembic_version",
        "books",
        "pipeline_runs",
        "pages",
        "doc_nodes",
        "chunks",
        "spheres",
        "units",
        "sphere_chunks",
        "sphere_edges",
        "assoc_edges",
        "validation_events",
        "llm_calls",
        "rate_buckets",
        "worker_heartbeats",
        "entities",
        "unit_entities",
        "unit_links",
        "skills",
        "skill_spheres",
    }
    assert expected.issubset(tables)
    assert len(tables) == 20


def test_status_check_constraint(db_session: Session) -> None:
    book = Book(
        title="Тест",
        source_path="/tmp/test.pdf",
        source_sha256=uuid.uuid4().hex,
        format="pdf",
        language="uk",
    )
    db_session.add(book)
    db_session.flush()
    run = PipelineRun(book_id=book.id, config={}, config_hash="abc", status="pending")
    waiting_run = PipelineRun(book_id=book.id, config={}, config_hash="abc", status="waiting")
    db_session.add_all([run, waiting_run])
    db_session.flush()

    bad_sphere = Sphere(
        run_id=run.id,
        name="S",
        description="desc",
        language="uk",
        book_order=0,
        status="deleted",
    )
    db_session.add(bad_sphere)
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_vector_dim(db_session: Session) -> None:
    book = Book(
        title="Тест",
        source_path="/tmp/test2.pdf",
        source_sha256=uuid.uuid4().hex,
        format="pdf",
        language="uk",
    )
    db_session.add(book)
    db_session.flush()
    run = PipelineRun(book_id=book.id, config={}, config_hash="abc", status="pending")
    waiting_run = PipelineRun(book_id=book.id, config={}, config_hash="abc", status="waiting")
    db_session.add_all([run, waiting_run])
    db_session.flush()
    node = DocNode(
        run_id=run.id,
        level=1,
        ordinal=0,
        title="Розділ 1",
        page_start=1,
        page_end=1,
        char_start=0,
        char_end=10,
        path="Тест > Розділ 1",
    )
    db_session.add(node)
    db_session.flush()

    bad_chunk = Chunk(
        run_id=run.id,
        doc_node_id=node.id,
        ordinal=0,
        text="Привіт",
        prefix="Тест > Розділ 1",
        page_start=1,
        page_end=1,
        embedding=[0.1] * 768,
    )
    db_session.add(bad_chunk)
    with pytest.raises(DataError):
        db_session.flush()


def test_detect_fts_config_returns_known_value(db_session: Session) -> None:
    cfg = detect_fts_config(db_session)
    assert cfg in {"ukrainian", "simple"}


def test_pipeline_run_worker_columns(db_session: Session) -> None:
    book = Book(
        title="Тест",
        source_path="/tmp/test3.pdf",
        source_sha256=uuid.uuid4().hex,
        format="pdf",
        language="uk",
    )
    db_session.add(book)
    db_session.flush()
    run = PipelineRun(book_id=book.id, config={}, config_hash="h")
    db_session.add(run)
    db_session.flush()
    db_session.refresh(run)
    assert run.claimed_by is None
    assert run.lease_until is None
    assert run.progress_seq == 0
    assert run.progress == {}
    assert run.profile == {}

    beat = WorkerHeartbeat(worker_id="w-1", current_run_id=run.id)
    db_session.add(beat)
    db_session.flush()
    db_session.refresh(beat)
    assert beat.beat_at is not None
    assert beat.current_run_id == run.id
    assert db_session.get(WorkerHeartbeat, "w-1") is not None
