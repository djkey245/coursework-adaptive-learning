"""Структура книги light-моделлю з рядків-кандидатів у заголовки (експеримент 09).

Без закладок PDF дерево за самим розміром шрифту ламається: номер «§ 2» і його назва
стоять різними рядками й різними шрифтами, «Розділ» набрано дрібніше за «§», а
пункти з переносом губляться. Код збирає кандидатів (рядки, більші за основний текст),
модель групує їх у заголовки й ставить рівні, код перевіряє відповідь: кожен
заголовок посилається на реальні рядки, тож вигадати назву модель не може.
"""

from __future__ import annotations

import re
import statistics
from collections.abc import Callable
from dataclasses import dataclass

from pydantic import BaseModel, Field

from al.ingest.model import Line, RawDocument

# Кандидат — рядок, набраний хоча б на 5 % більшим шрифтом за основний текст
# (пункти підручника історії: 12 pt при основному 10.7 pt).
SIZE_RATIO = 1.05
MAX_LINE_CHARS = 120
MAX_CONTENTS_CHARS = 8000
_CONTENTS_HEAD = re.compile(r"^\s*(зміст|contents|table of contents|содержание)\s*$", re.I | re.M)
# «Р О З Д І Л 2», «В С Т У П» — літери через пробіл (розрядка).
_SPACED = re.compile(r"\b(?:[^\W\d_] ){2,}[^\W\d_]\b")
# Рядок, що сам починає нумерований заголовок: «2.», «3.2», «§ 7», «Chapter 3», «РОЗДІЛ 2».
_NUMBERED = re.compile(
    r"^\s*(\d+(\.\d+)*\.?\s|§\s*\d|(розділ|частина|глава|chapter|part|appendix|додаток)\s+\w)",
    re.I,
)
_LABEL = re.compile(
    r"^\s*(розділ|частина|глава|тема|модуль|chapter|part|appendix|додаток|§)\s*[\dIVXLCА-ЯA-Z]",
    re.I,
)


@dataclass
class Candidate:
    id: int
    page: int
    size: float
    bold: bool
    text: str
    char_start: int
    y: float = 0.0


class HeadingOut(BaseModel):
    ids: list[int] = Field(min_length=1)
    level: int


class TreeStructureOut(BaseModel):
    headings: list[HeadingOut]


StructureFn = Callable[[str], TreeStructureOut]


def body_size(doc: RawDocument) -> float:
    """Розмір основного шрифту — найчастіший з урахуванням довжини рядків."""
    weighted: list[float] = []
    for page in doc.pages:
        for line in page.lines:
            weighted.extend([round(line.font_size, 1)] * len(line.text))
    return statistics.mode(weighted) if weighted else 0.0


def heading_candidates(
    doc: RawDocument, page_text_bounds: dict[int, tuple[int, int]]
) -> list[Candidate]:
    """Рядки, більші за основний текст, у порядку книги.

    У межах сторінки кандидати впорядковано згори вниз (`Line.y`), бо потік тексту PDF
    може ставити «РОЗДІЛ 2» з верхнього поля після «§ 7». Зсув у тексті (`char_start`)
    робимо неспадним: заголовок, що стоїть вище, починається не пізніше за нижчий.
    """
    body = body_size(doc)
    out: list[Candidate] = []
    for page in doc.pages:
        cursor = page_text_bounds[page.page_no][0]
        on_page: list[tuple[float, int, Line, str, int]] = []
        for order, line in enumerate(page.lines):
            text = " ".join(line.text.split())
            if (
                text
                and line.font_size >= body * SIZE_RATIO
                and len(text) <= MAX_LINE_CHARS
                and not text.isdigit()
            ):
                on_page.append((line.y, order, line, text, cursor))
            cursor += len(line.text) + 1
        on_page.sort(key=lambda t: (t[0], t[1]))
        for row in _rows(on_page):
            size = max(r[2].font_size for r in row)
            text = " ".join(r[3] for r in row)
            if len(text) <= MAX_LINE_CHARS:
                bold = any(r[2].bold for r in row)
                start = min(r[4] for r in row)
                out.append(
                    Candidate(
                        len(out), page.page_no, round(size, 1), bold, text, start, row[0][2].y
                    )
                )
    # Неспадний зсув у межах сторінки: вищий заголовок починається не пізніше за нижчий.
    for i in range(len(out) - 2, -1, -1):
        if out[i].page == out[i + 1].page:
            out[i].char_start = min(out[i].char_start, out[i + 1].char_start)
    return out


def _rows(
    lines: list[tuple[float, int, Line, str, int]],
) -> list[list[tuple[float, int, Line, str, int]]]:
    """Склеює рядки з однаковою висотою на сторінці (номер і назва з кодом різними шрифтами
    PDF віддає окремо: «7.3» + «The while statement»), кожен ряд — зліва направо."""
    rows: list[list[tuple[float, int, Line, str, int]]] = []
    for item in lines:
        line = item[2]
        if (
            rows
            and line.y > 0
            and abs(line.y - rows[-1][0][0]) < 0.4 * min(line.font_size, rows[-1][0][2].font_size)
        ):
            rows[-1].append(item)
        else:
            rows.append([item])
    return [sorted(r, key=lambda t: t[2].x) for r in rows]


def contents_text(doc: RawDocument) -> str:
    """Текст друкованого змісту: сторінка з заголовком «Зміст» і до двох наступних."""
    for i, page in enumerate(doc.pages):
        if _CONTENTS_HEAD.search(page.text):
            text = "\n".join(p.text for p in doc.pages[i : i + 3])
            return text[:MAX_CONTENTS_CHARS]
    return ""


def render_candidates(cands: list[Candidate]) -> str:
    return "\n".join(
        f"{c.id} | {c.page} | {c.size:g} | {'ж' if c.bold else ''} | {c.text}" for c in cands
    )


def _unspace(text: str) -> str:
    return _SPACED.sub(lambda m: m.group(0).replace(" ", ""), text)


def assemble(
    out: TreeStructureOut, cands: list[Candidate], max_level: int = 4
) -> list[tuple[int, str, int, int]]:
    """Перевіряє відповідь моделі й повертає (level, title, page, char_start) у порядку книги.

    Відкидаються id поза списком і вже використані; рівень обмежується 1..max_level.
    """
    used: set[int] = set()
    entries: list[tuple[int, int, str, int, int]] = []
    for h in out.headings:
        ids = sorted({i for i in h.ids if 0 <= i < len(cands) and i not in used})
        if not ids:
            continue
        used.update(ids)
        level = min(max(1, h.level), max_level)
        for seg in _split_glued([cands[i] for i in ids]):
            parts = [_unspace(c.text) for c in seg]
            # Мітку («РОЗДІЛ 2», «Chapter 3», «§ 7») ставимо на початок, навіть якщо
            # назва надрукована над нею.
            parts.sort(key=lambda t: not _LABEL.match(t))
            first = seg[0]
            entries.append((first.id, level, " ".join(parts).strip(), first.page, first.char_start))
    entries.sort()
    return [(level, title, page, start) for _id, level, title, page, start in entries]


def _split_glued(seg: list[Candidate]) -> list[list[Candidate]]:
    """Розрізає «заголовок», у який модель склеїла кілька сусідніх.

    Новий заголовок починається з рядка, якщо: інша сторінка; між id є пропуск; рядок
    нумерований, а в поточному вже є нумерований («1. Освіта» + «2. Наука»); рядок того
    ж шрифту, що й попередній, але далеко під ним (два окремі підзаголовки, не перенос).
    """
    groups: list[list[Candidate]] = [[seg[0]]]
    for prev, cur in zip(seg, seg[1:], strict=False):
        group = groups[-1]
        same_style = cur.size == prev.size and cur.bold == prev.bold
        far = cur.y > 0 and prev.y > 0 and cur.y - prev.y > 1.6 * cur.size
        numbered_twice = bool(_NUMBERED.match(_unspace(cur.text))) and any(
            _NUMBERED.match(_unspace(c.text)) for c in group
        )
        if cur.page != prev.page or cur.id != prev.id + 1 or numbered_twice or (same_style and far):
            groups.append([cur])
        else:
            group.append(cur)
    return groups


def structure_entries(
    doc: RawDocument,
    page_text_bounds: dict[int, tuple[int, int]],
    structure_fn: StructureFn,
    render_prompt: Callable[..., str],
) -> list[tuple[int, str, int, int]]:
    cands = heading_candidates(doc, page_text_bounds)
    if not cands:
        return []
    prompt = render_prompt(
        body_size=f"{body_size(doc):g}",
        contents=contents_text(doc) or "—",
        candidates=render_candidates(cands),
    )
    return assemble(structure_fn(prompt), cands)
