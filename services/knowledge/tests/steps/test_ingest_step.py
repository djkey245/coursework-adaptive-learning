"""Тести кроку ingest (скан, частковий текстовий шар, ліміт сторінок)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pymupdf
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from al.config import RunConfig, load_config
from al.db.models import Book, Page, PipelineRun, ValidationEvent
from al.ingest.model import BookTooLarge, ScanNotSupported
from al.llm.base import Clients
from al.llm.fakes import FakeDecision, FakeEmbedding, FakeGenerative
from al.steps.ingest import run_ingest


@dataclass
class _FakeStepContext:
    session: Session
    run: PipelineRun
    book: Book
    config: RunConfig
    clients: Clients
    source_path: Path
    events: list[tuple[str, dict]] = field(default_factory=list)

    def event(self, kind: str, payload: dict) -> None:
        self.events.append((kind, payload))
        self.session.add(
            ValidationEvent(run_id=self.run.id, step="ingest", kind=kind, payload=payload)
        )


def _make_pdf_with_empty_tail(path: Path, text_pages: int, empty_pages: int) -> None:
    doc = pymupdf.open()
    for i in range(text_pages):
        p = doc.new_page()
        p.insert_htmlbox(
            (72, 72, 520, 400),
            f"<p>Сторінка {i + 1}. Це повноцінний український навчальний текст про історію.</p>",
        )
    for _ in range(empty_pages):
        doc.new_page()
    doc.save(str(path))
    doc.close()


def _setup_ctx(session: Session, pdf_path: Path, *, max_pages: int = 1500) -> _FakeStepContext:
    cfg = load_config()
    cfg.limits.max_pages = max_pages
    book = Book(
        title="Тест",
        source_path=str(pdf_path),
        source_sha256=f"sha-{pdf_path.name}-{max_pages}",
        format="pdf",
        language="und",
    )
    session.add(book)
    session.flush()
    run = PipelineRun(book_id=book.id, config={}, config_hash="h", status="running")
    session.add(run)
    session.flush()
    clients = Clients(gen=FakeGenerative(), dec=FakeDecision(), emb=FakeEmbedding())  # type: ignore[arg-type]
    return _FakeStepContext(
        session=session,
        run=run,
        book=book,
        config=cfg,
        clients=clients,
        source_path=pdf_path,
    )


def test_ingest_scan_raises(db_session: Session, tmp_path: Path) -> None:
    pdf_path = tmp_path / "scan.pdf"
    _make_pdf_with_empty_tail(pdf_path, text_pages=0, empty_pages=10)
    ctx = _setup_ctx(db_session, pdf_path)

    with pytest.raises(ScanNotSupported) as exc_info:
        run_ingest(ctx)  # type: ignore[arg-type]
    assert len(exc_info.value.empty_pages) == 10


def test_ingest_partial_text_layer_emits_event(db_session: Session, tmp_path: Path) -> None:
    pdf_path = tmp_path / "partial.pdf"
    _make_pdf_with_empty_tail(pdf_path, text_pages=7, empty_pages=3)
    ctx = _setup_ctx(db_session, pdf_path)

    stats = run_ingest(ctx)  # type: ignore[arg-type]
    db_session.flush()
    assert stats["pages"] == 10
    assert ctx.events == [("partial_text_layer", {"pages": [8, 9, 10]})]
    pages_in_db = db_session.execute(select(Page).where(Page.run_id == ctx.run.id)).scalars().all()
    assert len(pages_in_db) == 10


def test_ingest_book_too_large(db_session: Session, tmp_path: Path) -> None:
    pdf_path = tmp_path / "three.pdf"
    _make_pdf_with_empty_tail(pdf_path, text_pages=3, empty_pages=0)
    ctx = _setup_ctx(db_session, pdf_path, max_pages=2)

    with pytest.raises(BookTooLarge):
        run_ingest(ctx)  # type: ignore[arg-type]


def test_check_size_rejects_by_chars() -> None:
    from al.config import Limits
    from al.ingest.model import PageText, RawDocument
    from al.steps.ingest import check_size

    doc = RawDocument(
        format="pdf",
        title="t",
        pages=[PageText(page_no=1, text="а" * 101, lines=[])],
        toc=[],
        language="uk",
    )
    with pytest.raises(BookTooLarge, match="101 симв."):
        check_size(doc, Limits(max_pages=10, max_chars=100))
    check_size(doc, Limits(max_pages=10, max_chars=200))
