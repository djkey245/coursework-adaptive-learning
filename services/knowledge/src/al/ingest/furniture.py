"""Прибирання колонтитулів і номерів сторінок PDF без прив'язки до шрифтів і розмітки.

Колонтитул — рядок на краю сторінки (перші чи останні EDGE_LINES), який з точністю
до цифр повторюється на багатьох сторінках: «226 Розділ 5», «Історія України. 11 клас».
Номер сторінки — рядок на краю лише з цифр. Інакше вони потрапляють у чанки та цитати
ОЗ (шум у 33 % цитат PDF, експеримент 07).
"""

from __future__ import annotations

import math
import re

from al.ingest.model import Line

EDGE_LINES = 2
MIN_PAGES = 5
# Частка сторінок, на яких має повторитися рядок; щонайменше 3 сторінки.
MIN_SHARE = 0.1
_DIGITS = re.compile(r"\d+")


def _key(text: str) -> str:
    return " ".join(_DIGITS.sub("#", text.lower()).split())


def _edge_indices(n: int) -> set[int]:
    return set(range(min(EDGE_LINES, n))) | set(range(max(0, n - EDGE_LINES), n))


def strip_page_furniture(pages: list[list[Line]]) -> list[list[Line]]:
    """Рядки сторінок без колонтитулів і номерів сторінок."""
    if len(pages) < MIN_PAGES:
        return pages
    pages_by_key: dict[str, set[int]] = {}
    for p_idx, lines in enumerate(pages):
        for i in _edge_indices(len(lines)):
            pages_by_key.setdefault(_key(lines[i].text), set()).add(p_idx)
    min_pages = max(3, math.ceil(MIN_SHARE * len(pages)))
    furniture = {k for k, ps in pages_by_key.items() if len(ps) >= min_pages}

    out: list[list[Line]] = []
    for lines in pages:
        edges = _edge_indices(len(lines))
        kept = [
            line
            for i, line in enumerate(lines)
            if not (i in edges and (_key(line.text) in furniture or line.text.strip().isdigit()))
        ]
        # Сторінка з самих «колонтитулів» — це, найпевніше, короткий зміст, а не шум:
        # порожня сторінка далі виглядала б як скан без текстового шару.
        out.append(kept or lines)
    return out
