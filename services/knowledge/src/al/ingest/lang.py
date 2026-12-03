"""Детерміноване визначення мови книги."""

from __future__ import annotations

from collections.abc import Sequence

from langdetect import DetectorFactory, LangDetectException, detect

DetectorFactory.seed = 0


def detect_language(text_or_pages: str | Sequence[str]) -> str:
    """Визначає мову тексту на вибірці до 20 непорожніх сторінок."""
    if isinstance(text_or_pages, str):
        sample = text_or_pages.strip()
    else:
        non_empty = [p.strip() for p in text_or_pages if p and p.strip()]
        sample = "\n\n".join(non_empty[:20])
    if len("".join(sample.split())) < 10:
        return "und"
    try:
        DetectorFactory.seed = 0
        return detect(sample)
    except LangDetectException:
        return "und"
