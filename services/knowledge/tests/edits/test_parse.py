"""Тести розбору правок повідомленням з перевіркою канонічного ID (Review Focus 5)."""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from al.db.models import Book, PipelineRun, Sphere
from al.edits.ops import ClarifyResult, MarkKnown, OpsResult
from al.edits.parse import _EditParseOut, parse_edit
from al.graph import load_graph
from al.roadmap.model import Roadmap


def test_parse_edit_resolves_merged_sphere_and_rejects_unknown_uuid(
    db_session: Session,
) -> None:
    book = Book(
        title="Історія",
        source_path="/tmp/ep.pdf",
        source_sha256=f"ep-{uuid.uuid4().hex}",
        format="pdf",
        language="uk",
    )
    db_session.add(book)
    db_session.flush()
    run = PipelineRun(book_id=book.id, config={}, config_hash="h", status="done")
    db_session.add(run)
    db_session.flush()

    canon = Sphere(
        run_id=run.id, name="Хмельниччина", description="Опис", language="uk", book_order=0
    )
    db_session.add(canon)
    db_session.flush()
    merged = Sphere(
        run_id=run.id,
        name="Війна 1648",
        description="Дубль",
        language="uk",
        book_order=1,
        merged_into=canon.id,
        status="rejected",
        status_reason="merged",
    )
    db_session.add(merged)
    db_session.flush()

    gv = load_graph(db_session, run.id)
    rm = Roadmap(run_id=run.id, goal="Ціль", targets=[canon.id], stages=[])

    # 1. Злитий ID -> замінюється канонічним
    class _MergedGen:
        def generate(self, prompt, schema, *, model, meta, thinking=None):
            return _EditParseOut(
                ops=[MarkKnown(sphere_id=merged.id)],
                explanation="Позначаємо сферу як відому",
            )

    res1 = parse_edit(
        "Я знаю про 1648",
        gv,
        rm,
        _MergedGen(),  # type: ignore[arg-type]
        "gemini-4-hydrogen",
        db_session,
    )
    assert isinstance(res1, OpsResult)
    assert res1.ops[0].sphere_id == canon.id  # type: ignore[union-attr]

    # 2. Вигаданий UUID -> ClarifyResult
    fake_id = uuid.uuid4()

    class _UnknownGen:
        def generate(self, prompt, schema, *, model, meta, thinking=None):
            return _EditParseOut(
                ops=[MarkKnown(sphere_id=fake_id)],
                explanation="Невідомо",
            )

    res2 = parse_edit(
        "Я знаю вигадку",
        gv,
        rm,
        _UnknownGen(),  # type: ignore[arg-type]
        "gemini-4-hydrogen",
        db_session,
    )
    assert isinstance(res2, ClarifyResult)
