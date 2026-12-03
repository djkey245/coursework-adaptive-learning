"""Моделі та винятки етапу ingest."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass
class Line:
    text: str
    font_size: float
    bold: bool
    # Верхній край рядка на сторінці (PDF); 0 — невідомо. Потік тексту PDF не завжди
    # іде згори вниз: заголовок розділу на полі може стояти після «§».
    y: float = 0.0
    x: float = 0.0


@dataclass
class PageText:
    page_no: int
    text: str
    lines: list[Line]


@dataclass
class TocEntry:
    level: int
    title: str
    page_no: int


@dataclass
class RawDocument:
    format: Literal["pdf", "epub"]
    title: str
    pages: list[PageText]
    toc: list[TocEntry]
    language: str


class IngestError(Exception):
    """Помилка читання або валідації джерела."""


class ScanNotSupported(IngestError):
    """Документ є сканом або має замало текстового шару."""

    def __init__(self, empty_pages: list[int]) -> None:
        self.empty_pages = empty_pages
        super().__init__(
            f"Скан без текстового шару не підтримується (порожніх сторінок: {len(empty_pages)})"
        )


class BookTooLarge(IngestError):
    """Книга перевищує ліміт конфігурації за сторінками або символами."""

    def __init__(self, pages: int, limit: int, *, unit: str = "стор.") -> None:
        self.pages = pages
        self.limit = limit
        self.unit = unit
        super().__init__(f"Книга має {pages} {unit}, що перевищує ліміт {limit}")
