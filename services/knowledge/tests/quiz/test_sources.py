"""Тести джерел розділів для тесту рівня."""

from __future__ import annotations

from pathlib import Path

import pymupdf
from sqlalchemy.orm import Session

from al.config import load_config
from al.db.models import Book, DocNode
from al.pipeline import create_run
from al.quiz.sources import Section, load_sections, teaching_sections, toc_anchor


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


def _s(title: str, level: int, leaf: bool = True, service: bool = False) -> Section:
    return Section(f"a:{title}:{level}", title, title, level, leaf, lambda: "", service)


def test_teaching_sections_drop_service_and_contents_copy() -> None:
    """Службові (позначка моделі) — з підрозділами; копія зі змісту — лишається оригінал."""
    secs = [
        _s("Предисловие", 1, service=True),
        _s("Часть I. Внутренний механизм", 1, leaf=False),
        _s("Глава 1. Изменения", 2),
        _s("Часть III. Методы", 1, leaf=False),
        _s("Предметный указатель", 2),
        _s("Об организации книги", 1, leaf=False, service=True),
        _s("Как читать", 2),
        _s("Часть I Внутренний механизм", 1, leaf=False),
        _s("Глава 1 Изменения", 2, leaf=False),
        _s("Упражнения", 3),
        _s("Глава 2 Реакция", 2, leaf=False),
        _s("Упражнения", 3),
        _s("Часть III Методы", 1, leaf=False),
        _s("Приложение Реорганизация кода", 1),
        _s("Словарь специальных терминов", 1, service=True),
        _s("Предметный указатель", 1, service=True),
    ]
    kept = [(s.title, s.level) for s in teaching_sections(secs)]
    assert kept == [
        ("Часть I Внутренний механизм", 1),
        ("Глава 1 Изменения", 2),
        ("Упражнения", 3),
        ("Глава 2 Реакция", 2),
        ("Упражнения", 3),
        ("Часть III Методы", 1),
        ("Приложение Реорганизация кода", 1),
    ]


def test_teaching_sections_keep_everything_if_all_filtered() -> None:
    secs = [_s("Contents", 1, service=True), _s("Index", 1, service=True)]
    assert teaching_sections(secs) == secs
