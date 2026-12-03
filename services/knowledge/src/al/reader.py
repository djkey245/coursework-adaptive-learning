"""Сторінки книги для читалки в інтерфейсі: текст сторінок і PDF-вирізка з оригіналу.

Нумерація — як у `pages.page_no` і в ідеях (сторінки файлу з 1; в EPUB «сторінка» — розділ).
"""

from __future__ import annotations

from pathlib import Path

import pymupdf
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from al.db.models import Book, Page, PipelineRun

# Скільки сторінок за один запит: тема — це кілька сторінок, а не розділ цілком.
MAX_PAGES = 40


class PageText(BaseModel):
    page_no: int
    text: str


class PagesOut(BaseModel):
    format: str
    page_count: int
    start: int
    end: int
    pages: list[PageText]


class BadRange(ValueError):
    """Діапазон сторінок поза книгою або задовгий."""


class NotPdf(ValueError):
    """PDF-вирізка можлива лише для PDF-книги."""


class SourceMissing(FileNotFoundError):
    """Файл книги зник зі сховища."""


def page_count(session: Session, run: PipelineRun) -> int:
    return int(session.scalar(select(func.max(Page.page_no)).where(Page.run_id == run.id)) or 0)


def clamp_range(start: int, end: int, total: int) -> tuple[int, int]:
    """Перевіряє діапазон `[start; end]` (включно); `end` обрізається до кінця книги."""
    if total <= 0 or start < 1 or start > total or end < start:
        raise BadRange(f"Сторінки {start}–{end} поза книгою (1–{total}).")
    end = min(end, total)
    if end - start + 1 > MAX_PAGES:
        raise BadRange(f"Не більше {MAX_PAGES} сторінок за раз.")
    return start, end


def read_pages(session: Session, run: PipelineRun, book: Book, start: int, end: int) -> PagesOut:
    total = page_count(session, run)
    start, end = clamp_range(start, end, total)
    rows = session.execute(
        select(Page.page_no, Page.text)
        .where(Page.run_id == run.id, Page.page_no >= start, Page.page_no <= end)
        .order_by(Page.page_no)
    ).all()
    return PagesOut(
        format=book.format,
        page_count=total,
        start=start,
        end=end,
        pages=[PageText(page_no=n, text=t) for n, t in rows],
    )


def pdf_excerpt(book: Book, start: int, end: int) -> bytes:
    """Сторінки `[start; end]` оригінального PDF окремим документом (з рисунками й версткою)."""
    if book.format != "pdf":
        raise NotPdf(book.format)
    path = Path(book.source_path)
    if not path.is_file():
        raise SourceMissing(str(path))
    with pymupdf.open(path) as src:
        start, end = clamp_range(start, end, src.page_count)
        out = pymupdf.open()
        try:
            out.insert_pdf(src, from_page=start - 1, to_page=end - 1)
            return bytes(out.tobytes(garbage=3, deflate=True))
        finally:
            out.close()
