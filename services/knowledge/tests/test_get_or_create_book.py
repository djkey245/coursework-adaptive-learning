"""get_or_create_book: та сама книга за sha256 і актуальний шлях до файлу."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import Engine

from al.db.session import session_scope
from al.pipeline import get_or_create_book

CONTENT = b"%PDF-1.4 synthetic book body"


def _write(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(CONTENT)
    return path


def test_known_book_with_missing_file_points_to_new_path(clean_db: Engine, tmp_path: Path) -> None:
    """Книгу обробили з хоста (CLI), потім завантажили в контейнер: старого шляху там немає."""
    old = _write(tmp_path / "host" / "source.pdf")
    with session_scope(clean_db) as s:
        first = get_or_create_book(s, old, title="Think Python")
        book_id = first.id
    old.unlink()

    new = _write(tmp_path / "data" / "books" / "sha.pdf")
    with session_scope(clean_db) as s:
        again = get_or_create_book(s, new)
        assert again.id == book_id
        assert again.source_path == str(new.resolve())
        assert again.title == "Think Python"


def test_known_book_with_existing_file_keeps_path(clean_db: Engine, tmp_path: Path) -> None:
    old = _write(tmp_path / "a" / "source.pdf")
    with session_scope(clean_db) as s:
        get_or_create_book(s, old)

    new = _write(tmp_path / "b" / "copy.pdf")
    with session_scope(clean_db) as s:
        again = get_or_create_book(s, new)
        assert again.source_path == str(old.resolve())
