"""Оцінка кількості токенів тексту без виклику API.

Калібровано `count_tokens` Gemini на чанках двох книг (2026-11-27, експеримент 04):
англійський текст — ≈3.3 символу на токен, кирилиця — ≈2.8. Евристика `символи / 4`
занижувала англійську на ≈20%, українську — на ≈40%.
"""

from __future__ import annotations

import math

ASCII_CHARS_PER_TOKEN = 3.3
OTHER_CHARS_PER_TOKEN = 2.8


def estimate_tokens(text: str) -> int:
    """Наближена кількість токенів: окремі коефіцієнти для ASCII та інших символів."""
    if not text:
        return 0
    ascii_chars = sum(1 for ch in text if ord(ch) < 128)
    other_chars = len(text) - ascii_chars
    return math.ceil(ascii_chars / ASCII_CHARS_PER_TOKEN + other_chars / OTHER_CHARS_PER_TOKEN)
