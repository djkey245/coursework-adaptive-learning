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
from al.tree_llm import ServiceNodesOut


class _GenWrap:
    """Як журнальований клієнт: `generate` повертає значення, а не `RawResult`."""

    def __init__(self, inner: FakeGenerative) -> None:
        self.inner = inner
        self.calls = inner.calls

    def generate(self, prompt, schema, *, model, meta, thinking=None):  # type: ignore[no-untyped-def]
        return self.inner.generate(prompt, schema, model=model, meta=meta).value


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


def test_tree_step_without_summaries_only_marks_service_sections(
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
        clients=Clients(gen=_GenWrap(fake_gen), dec=FakeDecision(), emb=FakeEmbedding()),  # type: ignore[arg-type]
        source_path=pdf_path,
    )
    stats = run_tree(ctx)  # type: ignore[arg-type]
    db_session.flush()

    assert stats["strategy"] == "toc"
    # Закладки є (структуру модель не будує), резюме вимкнено: лише позначка службових.
    assert [c[1] for c in fake_gen.calls] == ["tree_service"]
    assert "1 | 1 | Розділ 1 | 1 | " in fake_gen.calls[0][2]
    nodes = (
        db_session.execute(
            select(DocNode).where(DocNode.run_id == run.id).order_by(DocNode.ordinal)
        )
        .scalars()
        .all()
    )
    assert len(nodes) == 2
    assert nodes[1].path == "Книга > Розділ 1"


def test_tree_step_marks_service_node_with_children(db_session: Session, tmp_path: Path) -> None:
    """Модель позначила розділ службовим — позначка переходить на його підрозділи."""
    pdf_path = tmp_path / "svc.pdf"
    doc = pymupdf.open()
    for text in ("Передмова автора", "Деталі передмови", "Перший розділ про історію"):
        doc.new_page().insert_text((72, 72), text, fontname="helv")
    doc.set_toc([[1, "Передмова", 1], [2, "Деталі", 2], [1, "Розділ 1", 3]])
    doc.save(str(pdf_path))
    doc.close()

    cfg = load_config()
    cfg.steps["tree"].params["summaries"] = False
    fake_gen = FakeGenerative({"tree_service": lambda _p: ServiceNodesOut(ids=[1])})
    book = Book(
        title="Книга",
        source_path=str(pdf_path),
        source_sha256="tree-svc-sha",
        format="pdf",
        language="uk",
    )
    db_session.add(book)
    db_session.flush()
    run = PipelineRun(book_id=book.id, config={}, config_hash="h2", status="running")
    db_session.add(run)
    db_session.flush()
    ctx = _Ctx(
        session=db_session,
        run=run,
        book=book,
        config=cfg,
        clients=Clients(gen=_GenWrap(fake_gen), dec=FakeDecision(), emb=FakeEmbedding()),  # type: ignore[arg-type]
        source_path=pdf_path,
    )
    stats = run_tree(ctx)  # type: ignore[arg-type]
    nodes = db_session.execute(
        select(DocNode).where(DocNode.run_id == run.id).order_by(DocNode.ordinal)
    ).scalars()
    assert [(n.title, n.is_service) for n in nodes] == [
        ("Книга", False),
        ("Передмова", True),
        ("Деталі", True),
        ("Розділ 1", False),
    ]
    assert stats["service_nodes"] == 2
