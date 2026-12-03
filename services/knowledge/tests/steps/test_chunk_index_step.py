"""Тести кроків chunk_index (чанки, tsvector, сторінки) і chunk_embed (ембединги 1536)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from al.config import RunConfig, load_config
from al.db.models import Book, Chunk, DocNode, Page, PipelineRun
from al.llm.base import Clients
from al.llm.fakes import FakeDecision, FakeEmbedding, FakeGenerative
from al.steps.chunk_embed import run_chunk_embed
from al.steps.chunk_index import run_chunk_index


@dataclass
class _Ctx:
    session: Session
    run: PipelineRun
    book: Book
    config: RunConfig
    clients: Clients
    source_path: Path

    def event(self, kind: str, payload: dict) -> None:
        pass


def test_chunk_index_populates_embeddings_tsv_and_pages(db_session: Session) -> None:
    cfg = load_config()
    book = Book(
        title="Книга",
        source_path="/tmp/b.pdf",
        source_sha256="chunk-idx-sha",
        format="pdf",
        language="uk",
    )
    db_session.add(book)
    db_session.flush()
    run = PipelineRun(book_id=book.id, config={}, config_hash="h", status="running")
    db_session.add(run)
    db_session.flush()

    p1_text = "Перша сторінка тексту про Київську Русь."
    p2_text = "Друга сторінка тексту про Галицько-Волинську державу."
    full_text = f"{p1_text}\n\n{p2_text}"
    db_session.add_all(
        [
            Page(run_id=run.id, page_no=1, text=p1_text),
            Page(run_id=run.id, page_no=2, text=p2_text),
        ]
    )
    root = DocNode(
        run_id=run.id,
        parent_id=None,
        level=0,
        ordinal=0,
        title="Книга",
        page_start=1,
        page_end=2,
        char_start=0,
        char_end=len(full_text),
        path="Книга",
    )
    db_session.add(root)
    db_session.flush()

    leaf1 = DocNode(
        run_id=run.id,
        parent_id=root.id,
        level=1,
        ordinal=1,
        title="Розділ 1",
        page_start=1,
        page_end=1,
        char_start=0,
        char_end=len(p1_text) + 2,
        path="Книга > Розділ 1",
    )
    leaf2 = DocNode(
        run_id=run.id,
        parent_id=root.id,
        level=1,
        ordinal=2,
        title="Розділ 2",
        page_start=2,
        page_end=2,
        char_start=len(p1_text) + 2,
        char_end=len(full_text),
        path="Книга > Розділ 2",
    )
    db_session.add_all([leaf1, leaf2])
    db_session.flush()

    # Використовуємо прямий адаптер поверх FakeEmbedding без журналу
    fake_emb = FakeEmbedding()

    class _EmbWrap:
        def embed(self, texts, *, task, model, meta, dim=1536):
            return fake_emb.embed(texts, task=task, model=model, meta=meta, dim=dim).value

        def embed_batch(self, texts, *, task, model, meta, dim=1536, job_name=None, wait=True):
            return fake_emb.embed(texts, task=task, model=model, meta=meta, dim=dim).value

    ctx = _Ctx(
        session=db_session,
        run=run,
        book=book,
        config=cfg,
        clients=Clients(gen=FakeGenerative(), dec=FakeDecision(), emb=_EmbWrap()),  # type: ignore[arg-type]
        source_path=Path("/tmp/b.pdf"),
    )
    stats = run_chunk_index(ctx)  # type: ignore[arg-type]
    db_session.flush()

    assert stats["chunks"] == 2
    chunks = (
        db_session.execute(select(Chunk).where(Chunk.run_id == run.id).order_by(Chunk.ordinal))
        .scalars()
        .all()
    )
    assert len(chunks) == 2
    # chunk_index ембединги не рахує — це окремий крок, паралельний extract
    assert all(ch.embedding is None for ch in chunks)
    assert chunks[0].tsv is not None
    assert (chunks[0].page_start, chunks[0].page_end) == (1, 1)
    assert (chunks[1].page_start, chunks[1].page_end) == (2, 2)

    embed_stats = run_chunk_embed(ctx)  # type: ignore[arg-type]
    db_session.flush()
    assert embed_stats["chunks"] == 2
    for ch in chunks:
        db_session.refresh(ch)
        assert ch.embedding is not None and len(ch.embedding) == 1536
