"""Тести кроку tree (запис DocNode у БД та вимкнені резюме)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pymupdf
from sqlalchemy import select
from sqlalchemy.orm import Session

from al.config import RunConfig, load_config
from al.db.models import Book, DocNode, PipelineRun
from al.llm.base import Clients
from al.llm.fakes import FakeDecision, FakeEmbedding, FakeGenerative
from al.steps.tree import run_tree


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


def test_tree_step_without_summaries_makes_no_llm_calls(
    db_session: Session, tmp_path: Path
) -> None:
    pdf_path = tmp_path / "tree.pdf"
    doc = pymupdf.open()
    p1 = doc.new_page()
    p1.insert_htmlbox(
        (72, 72, 520, 400),
        '<p style="font-size:18pt">Розділ 1</p>'
        '<p style="font-size:12pt">Текст першого розділу про історію України.</p>',
    )
    doc.set_toc([[1, "Розділ 1", 1]])
    doc.save(str(pdf_path))
    doc.close()

    cfg = load_config()
    cfg.steps["tree"].params["summaries"] = False
    fake_gen = FakeGenerative()

    book = Book(
        title="Книга",
        source_path=str(pdf_path),
        source_sha256="tree-step-sha",
        format="pdf",
        language="uk",
    )
    db_session.add(book)
    db_session.flush()
    run = PipelineRun(book_id=book.id, config={}, config_hash="h", status="running")
    db_session.add(run)
    db_session.flush()

    ctx = _Ctx(
        session=db_session,
        run=run,
        book=book,
        config=cfg,
        clients=Clients(gen=fake_gen, dec=FakeDecision(), emb=FakeEmbedding()),  # type: ignore[arg-type]
        source_path=pdf_path,
    )
    stats = run_tree(ctx)  # type: ignore[arg-type]
    db_session.flush()

    assert stats["strategy"] == "toc"
    assert len(fake_gen.calls) == 0
    nodes = (
        db_session.execute(
            select(DocNode).where(DocNode.run_id == run.id).order_by(DocNode.ordinal)
        )
        .scalars()
        .all()
    )
    assert len(nodes) == 2
    assert nodes[1].path == "Книга > Розділ 1"
