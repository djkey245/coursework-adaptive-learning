"""Тести джерел розділів для тесту рівня."""

from __future__ import annotations

from pathlib import Path

import pymupdf
from sqlalchemy.orm import Session

from al.config import load_config
from al.db.models import Book, DocNode
from al.pipeline import create_run
from al.quiz.sources import load_sections, toc_anchor


def _make_pdf(path: Path, *, toc: bool = True) -> None:
    doc = pymupdf.open()
    for text in (
        "Chapter one intro",
        "Arrays store elements contiguously",
        "Chapter two about lists",
    ):
        page = doc.new_page()
        page.insert_text((72, 72), text, fontname="helv")
    if toc:
        doc.set_toc([[1, "Розділ 1", 1], [2, "1.1 Масиви", 2], [1, "Розділ 2", 3]])
    doc.save(str(path))
    doc.close()


def _book_run(session: Session, path: Path, fmt: str = "pdf"):
    book = Book(
        title="К",
        source_path=str(path),
        source_sha256=f"sha-{path.name}",
        format=fmt,
        language="uk",
    )
    session.add(book)
    session.flush()
    run = create_run(session, book, load_config())
    return book, run


def test_sections_from_pdf_bookmarks(db_session: Session, tmp_path: Path) -> None:
    pdf = tmp_path / "b.pdf"
    _make_pdf(pdf)
    book, run = _book_run(db_session, pdf)
    secs = load_sections(db_session, run, book)
    assert secs is not None and len(secs) == 3
    assert all(s.anchor.startswith("toc:v1:") for s in secs)
    assert [s.is_leaf for s in secs] == [False, True, True]
    assert "Arrays store elements" in secs[1].text()
    assert secs[1].path == "Розділ 1 › 1.1 Масиви"


def test_sections_prefer_doc_nodes(db_session: Session, tmp_path: Path) -> None:
    pdf = tmp_path / "b2.pdf"
    _make_pdf(pdf)
    book, run = _book_run(db_session, pdf)
    root = DocNode(
        run_id=run.id,
        level=0,
        ordinal=0,
        title="К",
        page_start=1,
        page_end=3,
        char_start=0,
        char_end=10,
        path="К",
    )
    db_session.add(root)
    db_session.flush()
    ch = DocNode(
        run_id=run.id,
        parent_id=root.id,
        level=1,
        ordinal=1,
        title="Розділ 1",
        page_start=1,
        page_end=3,
        char_start=0,
        char_end=10,
        path="К > Розділ 1",
    )
    db_session.add(ch)
    db_session.flush()
    secs = load_sections(db_session, run, book)
    assert secs is not None and len(secs) == 1
    assert secs[0].anchor == f"node:{ch.id}"
    assert secs[0].is_leaf


def test_pdf_without_bookmarks_not_ready(db_session: Session, tmp_path: Path) -> None:
    pdf = tmp_path / "b3.pdf"
    _make_pdf(pdf, toc=False)
    book, run = _book_run(db_session, pdf)
    assert load_sections(db_session, run, book) is None


def test_toc_anchor_stable() -> None:
    assert toc_anchor(2, "1.1  Масиви") == toc_anchor(2, "масиви")
    assert toc_anchor(2, "Масиви") != toc_anchor(3, "Масиви")
