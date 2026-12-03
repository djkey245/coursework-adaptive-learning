"""Тести кроку ground: групування за розділом і відхилення непідтверджених ОЗ."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.orm import Session

from al.config import RunConfig, load_config
from al.db.models import Book, Chunk, DocNode, PipelineRun, Sphere, Unit, ValidationEvent
from al.llm.base import Clients, ProbSource, YesNo
from al.llm.fakes import FakeEmbedding, FakeGenerative
from al.steps.ground import run_ground


@dataclass
class _Ctx:
    session: Session
    run: PipelineRun
    book: Book
    config: RunConfig
    clients: Clients
    source_path: Path

    def progress_counter(self, total: int):
        return lambda: None

    def event(self, kind: str, payload: dict) -> None:
        self.session.add(
            ValidationEvent(run_id=self.run.id, step="ground", kind=kind, payload=payload)
        )


def test_ground_groups_by_chapter_and_rejects_ungrounded(db_session: Session) -> None:
    cfg = load_config()
    cfg.steps["ground"].params["p_threshold"] = 0.5

    book = Book(
        title="Історія",
        source_path="/tmp/gr.pdf",
        source_sha256=f"ground-{uuid.uuid4().hex}",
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
        title="Розділ 1",
        page_start=1,
        page_end=1,
        char_start=0,
        char_end=100,
        path="Історія > Розділ 1",
    )
    ch2 = DocNode(
        run_id=run.id,
        level=1,
        ordinal=1,
        title="Розділ 2",
        page_start=2,
        page_end=2,
        char_start=100,
        char_end=200,
        path="Історія > Розділ 2",
    )
    db_session.add_all([ch1, ch2])
    db_session.flush()

    c1 = Chunk(
        run_id=run.id,
        doc_node_id=ch1.id,
        ordinal=0,
        text="Текст першого розділу.",
        prefix=ch1.path,
        page_start=1,
        page_end=1,
    )
    c2 = Chunk(
        run_id=run.id,
        doc_node_id=ch2.id,
        ordinal=1,
        text="Текст другого розділу.",
        prefix=ch2.path,
        page_start=2,
        page_end=2,
    )
    db_session.add_all([c1, c2])
    db_session.flush()

    s1 = Sphere(
        run_id=run.id, name="С1", description="Д1", language="uk", doc_node_id=ch1.id, book_order=0
    )
    s2 = Sphere(
        run_id=run.id, name="С2", description="Д2", language="uk", doc_node_id=ch2.id, book_order=1
    )
    db_session.add_all([s1, s2])
    db_session.flush()

    units = [
        Unit(
            run_id=run.id,
            sphere_id=s1.id,
            type="fact",
            text="Підтверджено 1",
            language="uk",
            quote="Текст",
            evidence_chunk_ids=[c1.id],
        ),
        Unit(
            run_id=run.id,
            sphere_id=s1.id,
            type="fact",
            text="Підтверджено 2",
            language="uk",
            quote="Текст",
            evidence_chunk_ids=[c1.id],
        ),
        Unit(
            run_id=run.id,
            sphere_id=s2.id,
            type="fact",
            text="Слабке твердження",
            language="uk",
            quote="Текст",
            evidence_chunk_ids=[c2.id],
        ),
        Unit(
            run_id=run.id,
            sphere_id=s2.id,
            type="fact",
            text="Підтверджено 4",
            language="uk",
            quote="Текст",
            evidence_chunk_ids=[c2.id],
        ),
    ]
    db_session.add_all(units)
    db_session.flush()

    calls = 0

    class _DecWrap:
        def yes_no(self, context, questions, *, model, meta):
            nonlocal calls
            calls += 1
            return [
                YesNo(
                    p_yes=0.2 if "Слабке" in q else 0.9,
                    source=ProbSource.native,
                )
                for q in questions
            ]

    ctx = _Ctx(
        session=db_session,
        run=run,
        book=book,
        config=cfg,
        clients=Clients(gen=FakeGenerative(), dec=_DecWrap(), emb=FakeEmbedding()),  # type: ignore[arg-type]
        source_path=Path("/tmp/gr.pdf"),
    )
    stats = run_ground(ctx)  # type: ignore[arg-type]
    db_session.flush()

    assert calls == 2
    assert stats["ungrounded"] == 1
    assert units[2].status == "rejected"
    assert units[2].status_reason == "ungrounded"
    assert units[0].status == "proposed"
    assert units[0].p == 0.9
