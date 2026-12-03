"""Тести кроку associate: міжроздільні пари, виключення prerequisite, вибір типу."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from al.config import RunConfig, load_config
from al.db.models import AssocEdge, Book, DocNode, PipelineRun, Sphere, SphereEdge
from al.llm.base import Choice, Clients, ProbSource
from al.llm.fakes import FakeEmbedding, FakeGenerative
from al.steps.associate import run_associate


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
    v[idx] = 1.0
    return v


def test_associate_skips_same_chapter_and_prereq_pairs(db_session: Session) -> None:
    cfg = load_config()
    book = Book(
        title="Історія",
        source_path="/tmp/assoc.pdf",
        source_sha256=f"assoc-{uuid.uuid4().hex}",
        format="pdf",
        language="uk",
    )
    db_session.add(book)
    db_session.flush()
    run = PipelineRun(book_id=book.id, config={}, config_hash="h", status="running")
    db_session.add(run)
    db_session.flush()

    ch1 = DocNode(
        run_id=run.id,
        level=1,
        ordinal=0,
        title="Р1",
        page_start=1,
        page_end=1,
        char_start=0,
        char_end=10,
        path="Історія > Р1",
    )
    ch2 = DocNode(
        run_id=run.id,
        level=1,
        ordinal=1,
        title="Р2",
        page_start=2,
        page_end=2,
        char_start=10,
        char_end=20,
        path="Історія > Р2",
    )
    db_session.add_all([ch1, ch2])
    db_session.flush()

    # s1 і s2 в одному розділі Р1 (не мають перевірятися), s3 в Р2
    # між s1 і s3 є prerequisite (теж пропускається), отже перевіряється лише (s2, s3)
    s1 = Sphere(
        run_id=run.id,
        name="S1",
        description="D1",
        language="uk",
        doc_node_id=ch1.id,
        book_order=0,
        embedding=_vec(0),
    )
    s2 = Sphere(
        run_id=run.id,
        name="S2",
        description="D2",
        language="uk",
        doc_node_id=ch1.id,
        book_order=1,
        embedding=_vec(0),
    )
    s3 = Sphere(
        run_id=run.id,
        name="S3",
        description="D3",
        language="uk",
        doc_node_id=ch2.id,
        book_order=2,
        embedding=_vec(0),
    )
    db_session.add_all([s1, s2, s3])
    db_session.flush()

    db_session.add(
        SphereEdge(
            run_id=run.id,
            src_id=s1.id,
            dst_id=s3.id,
            type="prerequisite",
            p=0.9,
            status="proposed",
        )
    )
    db_session.flush()

    checked_questions: list[str] = []

    class _DecWrap:
        def choice(self, context, question, options, *, model, meta, allow_none=True):
            checked_questions.append(question)
            return Choice(index=2, probs=[0.1, 0.1, 0.7, 0.1], source=ProbSource.native)

    ctx = _Ctx(
        session=db_session,
        run=run,
        book=book,
        config=cfg,
        clients=Clients(gen=FakeGenerative(), dec=_DecWrap(), emb=FakeEmbedding()),  # type: ignore[arg-type]
        source_path=Path("/tmp/assoc.pdf"),
    )
    stats = run_associate(ctx)  # type: ignore[arg-type]
    db_session.flush()

    assert stats["pairs_checked"] == 1
    assert "«S2»" in checked_questions[0] and "«S3»" in checked_questions[0]
    assocs = db_session.execute(select(AssocEdge).where(AssocEdge.run_id == run.id)).scalars().all()
    assert len(assocs) == 1
    assert assocs[0].type == "causes"
    assert assocs[0].p == 0.7
