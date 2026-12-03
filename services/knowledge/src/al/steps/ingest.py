"""Крок ingest: розбір PDF/EPUB, перевірка ліміту й текстового шару."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from sqlalchemy import delete

from al.config import Limits
from al.db.models import Page
from al.ingest.epub import read_epub
from al.ingest.model import BookTooLarge, RawDocument, ScanNotSupported
from al.ingest.pdf import read_pdf

if TYPE_CHECKING:
    from al.pipeline import StepContext

MIN_NON_WS_CHARS_PER_PAGE = 30


def read_document(path: Path, fmt: str | None = None) -> RawDocument:
    """Зчитує PDF або EPUB за форматом або розширенням файлу."""
    resolved_fmt = fmt or path.suffix.lower().lstrip(".")
    if resolved_fmt == "pdf":
        return read_pdf(path)
    if resolved_fmt == "epub":
        return read_epub(path)
    raise ValueError(f"Непідтримуваний формат файлу: {resolved_fmt!r}")


def check_size(doc: RawDocument, limits: Limits) -> None:
    """Відхиляє книгу понад ліміт сторінок або символів (BookTooLarge)."""
    if len(doc.pages) > limits.max_pages:
        raise BookTooLarge(len(doc.pages), limits.max_pages)
    chars = sum(len(p.text) for p in doc.pages)
    if chars > limits.max_chars:
        raise BookTooLarge(chars, limits.max_chars, unit="симв.")


def check_text_layer(doc: RawDocument) -> list[int]:
    """Повертає номери сторінок без тексту; ScanNotSupported, якщо таких половина й більше."""
    empty_pages = [
        p.page_no for p in doc.pages if len("".join(p.text.split())) < MIN_NON_WS_CHARS_PER_PAGE
    ]
    total_pages = len(doc.pages)
    empty_ratio = (len(empty_pages) / total_pages) if total_pages > 0 else 1.0
    if empty_ratio >= 0.5:
        raise ScanNotSupported(empty_pages)
    return empty_pages


def run_ingest(ctx: StepContext) -> dict[str, object]:
    """Виконує крок ingest: записує сторінки в БД і мову книги."""
    doc = read_document(ctx.source_path, fmt=ctx.book.format)

    check_size(doc, ctx.config.limits)

    total_pages = len(doc.pages)
    empty_pages = check_text_layer(doc)
    if empty_pages:
        ctx.event("partial_text_layer", {"pages": empty_pages})

    ctx.book.language = doc.language
    ctx.session.execute(delete(Page).where(Page.run_id == ctx.run.id))
    for page in doc.pages:
        ctx.session.add(Page(run_id=ctx.run.id, page_no=page.page_no, text=page.text))

    return {
        "pages": total_pages,
        "empty_pages": len(empty_pages),
        "language": doc.language,
        "toc_entries": len(doc.toc),
    }
