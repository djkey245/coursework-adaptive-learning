"""Тести кроку bind: top_k, обмеження 254 варіанти, allow_none і докази з extract."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from al.config import RunConfig, load_config
from al.db.models import Book, Chunk, DocNode, PipelineRun, Sphere, SphereChunk, Unit
from al.llm.base import Choice, Clients, ProbSource
from al.llm.fakes import FakeEmbedding, FakeGenerative
from al.steps.bind import run_bind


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


def _vec(idx: int) -> list[float]:
    v = [0.0] * 1536
    v[idx % 1536] = 1.0
    return v


def _setup_bind(
    session: Session,
    num_spheres: int,
    choice_fn,
    *,
    with_extract_unit: bool = False,
) -> tuple[_Ctx, Chunk, list[Sphere]]:
    cfg = load_config()
    book = Book(
        title="Історія",
        source_path="/tmp/bind.pdf",
        source_sha256=f"bind-{uuid.uuid4().hex}",
        format="pdf",
        language="uk",
    )
    session.add(book)
    session.flush()
    run = PipelineRun(book_id=book.id, config={}, config_hash="h", status="running")
    session.add(run)
    session.flush()

    chap = DocNode(
        run_id=run.id,
        level=1,
        ordinal=0,
        title="Розділ 1",
        page_start=1,
        page_end=1,
        char_start=0,
        char_end=100,
        path="Історія > Розділ 1",
    )
    session.add(chap)
    session.flush()

    chunk = Chunk(
        run_id=run.id,
        doc_node_id=chap.id,
        ordinal=0,
        text="Текст чанка для прив'язки до сфер.",
        prefix=chap.path,
        page_start=1,
        page_end=1,
        embedding=_vec(0),
    )
    session.add(chunk)
    session.flush()

    spheres: list[Sphere] = []
    for i in range(num_spheres):
        sp = Sphere(
            run_id=run.id,
            name=f"Сфера {i}",
            description=f"Опис {i}",
            language="uk",
            doc_node_id=chap.id,
            book_order=i,
            embedding=_vec(i),
        )
        session.add(sp)
        spheres.append(sp)
    session.flush()

    if with_extract_unit and spheres:
        session.add(
            Unit(
                run_id=run.id,
                sphere_id=spheres[0].id,
                type="fact",
                text="Факт",
                language="uk",
                quote="Текст чанка",
                evidence_chunk_ids=[chunk.id],
                status="proposed",
            )
        )
        session.flush()

    seen_options_len: list[int] = []

    class _DecWrap:
        def choice(self, context, question, options, *, model, meta, allow_none=True):
            seen_options_len.append(len(options))
            idx, probs = choice_fn(context, question, options)
            return Choice(index=idx, probs=probs, source=ProbSource.native)

    ctx = _Ctx(
        session=session,
        run=run,
        book=book,
        config=cfg,
        clients=Clients(gen=FakeGenerative(), dec=_DecWrap(), emb=FakeEmbedding()),  # type: ignore[arg-type]
        source_path=Path("/tmp/bind.pdf"),
    )
    ctx._seen_options_len = seen_options_len  # type: ignore[attr-defined]
    return ctx, chunk, spheres


def test_bind_top_k_and_p_min(db_session: Session) -> None:
    ctx, chunk, _spheres = _setup_bind(
        db_session,
        3,
        lambda _c, _q, _o: (0, [0.7, 0.2, 0.1]),
    )
    ctx.config.steps["bind"].params["top_k"] = 2
    ctx.config.steps["bind"].params["p_min"] = 0.15

    run_bind(ctx)  # type: ignore[arg-type]
    db_session.flush()

    rows = (
        db_session.execute(
            select(SphereChunk)
            .where(SphereChunk.run_id == ctx.run.id, SphereChunk.chunk_id == chunk.id)
            .order_by(SphereChunk.rank)
        )
        .scalars()
        .all()
    )
    assert [r.rank for r in rows] == [1, 2]
    assert rows[0].p == 0.7
    assert rows[1].p == 0.2


def test_bind_caps_candidates_at_254(db_session: Session) -> None:
    ctx, _chunk, _spheres = _setup_bind(
        db_session,
        300,
        lambda _c, _q, opts: (0, [0.5] + [0.0] * (len(opts) - 1)),
    )
    run_bind(ctx)  # type: ignore[arg-type]
    assert ctx._seen_options_len == [254]  # type: ignore[attr-defined]


def test_bind_none_and_below_p_min_keeps_extract_only(db_session: Session) -> None:
    ctx, chunk, spheres = _setup_bind(
        db_session,
        3,
        lambda _c, _q, _o: (None, [0.05, 0.05, 0.05]),
        with_extract_unit=True,
    )
    ctx.config.steps["bind"].params["p_min"] = 0.3

    run_bind(ctx)  # type: ignore[arg-type]
    db_session.flush()

    rows = (
        db_session.execute(select(SphereChunk).where(SphereChunk.run_id == ctx.run.id))
        .scalars()
        .all()
    )
    assert len(rows) == 1
    assert rows[0].rank == 0
    assert rows[0].sphere_id == spheres[0].id
    assert rows[0].chunk_id == chunk.id
