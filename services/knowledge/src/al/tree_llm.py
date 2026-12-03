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

from al.ingest.model import Line, PageText, RawDocument

# Кандидат — рядок, набраний хоча б на 5 % більшим шрифтом за основний текст
# (пункти підручника історії: 12 pt при основному 10.7 pt).
SIZE_RATIO = 1.05
MAX_LINE_CHARS = 120
MAX_CONTENTS_CHARS = 8000
# Сторінки змісту визначає модель: показуємо їй стільки перших і останніх сторінок книги,
# кожну обрізану до CONTENTS_PAGE_CHARS символів.
CONTENTS_HEAD_PAGES = 15
CONTENTS_TAIL_PAGES = 10
CONTENTS_PAGE_CHARS = 1500
# Рядок із номером сторінки наприкінці: «Глава 1 ..... 25», «Глава 1  25» або сам «25».
_PAGE_REF = re.compile(r"(^|\s|\.{2,}|…)\d{1,4}\s*$")
# Продовження змісту за межею показаних сторінок: щонайменше стільки рядків із номерами.
TOC_MIN_REFS = 6
TOC_MIN_SHARE = 0.35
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


class ContentsPagesOut(BaseModel):
    pages: list[int] = Field(default_factory=list)


StructureFn = Callable[[str], TreeStructureOut]
ContentsFn = Callable[[str], ContentsPagesOut]


def body_size(doc: RawDocument) -> float:
    """Розмір основного шрифту — найчастіший з урахуванням довжини рядків."""
    weighted: list[float] = []
    for page in doc.pages:
        for line in page.lines:
            weighted.extend([round(line.font_size, 1)] * len(line.text))
    return statistics.mode(weighted) if weighted else 0.0


def _toc_like(text: str) -> bool:
    """Сторінка схожа на продовження змісту: багато рядків закінчуються номером сторінки."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    refs = sum(1 for ln in lines if _PAGE_REF.search(ln))
    return refs >= TOC_MIN_REFS and refs >= TOC_MIN_SHARE * len(lines)


def edge_pages(
    doc: RawDocument, head: int = CONTENTS_HEAD_PAGES, tail: int = CONTENTS_TAIL_PAGES
) -> list[PageText]:
    """Перші `head` і останні `tail` сторінок книги без повторів, у порядку книги."""
    pages = doc.pages
    if len(pages) <= head + tail:
        return list(pages)
    return [*pages[:head], *pages[-tail:]]


def render_pages(pages: list[PageText], max_chars: int = CONTENTS_PAGE_CHARS) -> str:
    return "\n\n".join(f"=== сторінка {p.page_no} ===\n{p.text[:max_chars]}" for p in pages)


def contents_pages(
    doc: RawDocument, ask: ContentsFn, render_prompt: Callable[..., str]
) -> list[int]:
    """Сторінки друкованого змісту за рішенням моделі.

    Модель бачить перші й останні сторінки книги (`edge_pages`) і називає сторінки змісту
    будь-якою мовою й під будь-якою назвою. Номери поза показаними відкидаються. Якщо зміст
    доходить до краю показаного вікна, він продовжується сторінками, де більшість рядків
    закінчується номером сторінки.
    """
    shown = edge_pages(doc)
    if not shown:
        return []
    out = ask(render_prompt(pages=render_pages(shown)))
    allowed = {p.page_no for p in shown}
    found = sorted({n for n in out.pages if n in allowed})
    if not found:
        return []
    index = {p.page_no: i for i, p in enumerate(doc.pages)}
    shown_nos = [p.page_no for p in shown]
    result = list(found)
    # Зміст довший за вікно: остання знайдена сторінка — край показаного блоку.
    for edge in {shown_nos[min(len(shown_nos), CONTENTS_HEAD_PAGES) - 1], shown_nos[-1]}:
        if edge not in found:
            continue
        i = index[edge] + 1
        while i < len(doc.pages) and _toc_like(doc.pages[i].text):
            result.append(doc.pages[i].page_no)
            i += 1
    return sorted(set(result))


def heading_candidates(
    doc: RawDocument,
    page_text_bounds: dict[int, tuple[int, int]],
    skip_pages: set[int] | None = None,
) -> list[Candidate]:
    """Рядки, більші за основний текст, у порядку книги; сторінки `skip_pages` пропускаються.

    У межах сторінки кандидати впорядковано згори вниз (`Line.y`), бо потік тексту PDF
    може ставити «РОЗДІЛ 2» з верхнього поля після «§ 7». Зсув у тексті (`char_start`)
    робимо неспадним: заголовок, що стоїть вище, починається не пізніше за нижчий.
    """
    body = body_size(doc)
    skip = skip_pages or set()
    out: list[Candidate] = []
    for page in doc.pages:
        if page.page_no in skip:
            continue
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


def contents_text(doc: RawDocument, pages: list[int]) -> str:
    """Текст друкованого змісту (сторінки `pages`), до MAX_CONTENTS_CHARS."""
    nos = set(pages)
    text = "\n".join(p.text for p in doc.pages if p.page_no in nos)
    return text[:MAX_CONTENTS_CHARS]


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
    contents: list[int] | None = None,
) -> list[tuple[int, str, int, int]]:
    """Заголовки книги від моделі; `contents` — сторінки друкованого змісту (`contents_pages`).

    Рядки змісту часто набрано більшим шрифтом, тож без пропуску цих сторінок модель брала їх
    за заголовки, і копія змісту ставала окремими «частинами» з нульовим обсягом.
    """
    toc = contents or []
    cands = heading_candidates(doc, page_text_bounds, set(toc))
    if not cands:
        return []
    prompt = render_prompt(
        body_size=f"{body_size(doc):g}",
        contents=contents_text(doc, toc) or "—",
        candidates=render_candidates(cands),
    )
    return assemble(structure_fn(prompt), cands)


# Службові розділи: модель бачить вузли до цього рівня, підрозділи успадковують позначку.
SERVICE_MAX_LEVEL = 2
SERVICE_PREVIEW_CHARS = 200


@dataclass
class ServiceNode:
    """Розділ дерева для рішення моделі, чи він службовий."""

    id: int
    level: int
    path: str
    page_start: int
    page_end: int
    preview: str


class ServiceNodesOut(BaseModel):
    ids: list[int] = Field(default_factory=list)


ServiceFn = Callable[[str], ServiceNodesOut]


def render_service_nodes(nodes: list[ServiceNode]) -> str:
    def pages(n: ServiceNode) -> str:
        return str(n.page_start) if n.page_end <= n.page_start else f"{n.page_start}–{n.page_end}"

    return "\n".join(
        f"{n.id} | {n.level} | {n.path} | {pages(n)} | "
        + " ".join(n.preview.split())[:SERVICE_PREVIEW_CHARS]
        for n in nodes
    )


def service_node_ids(
    nodes: list[ServiceNode], ask: ServiceFn, render_prompt: Callable[..., str]
) -> set[int]:
    """Номери службових розділів (передмова, зміст, покажчик…) за рішенням моделі.

    Без ключових слів: модель бачить шлях, сторінки й початок тексту розділу. Номери поза
    списком відкидаються.
    """
    if not nodes:
        return set()
    out = ask(render_prompt(nodes=render_service_nodes(nodes)))
    valid = {n.id for n in nodes}
    return {i for i in out.ids if i in valid}
