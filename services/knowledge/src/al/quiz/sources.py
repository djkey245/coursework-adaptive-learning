"""Джерела розділів книги для тесту рівня: дерево запуску або закладки джерела."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass

import pymupdf
from sqlalchemy import select
from sqlalchemy.orm import Session

from al.config import RunConfig, StepConfig, default_config_path, load_config
from al.db.models import Book, DocNode, Page, PipelineRun
from al.ingest.epub import read_epub

PATH_SEP = " › "
_LEADING_NUMBERING = re.compile(r"^[\d.\s]+")
_NON_ALNUM = re.compile(r"[^\w\s]+")


@dataclass(frozen=True)
class Section:
    """Розділ книги, на який можна поставити питання."""

    anchor: str
    title: str
    path: str
    level: int
    is_leaf: bool
    text: Callable[[], str]
    # Службовий розділ дерева (позначка моделі в кроці tree); у закладок PDF/EPUB — False.
    service: bool = False


def step_config(cfg: RunConfig, name: str) -> StepConfig:
    """Налаштування кроку з конфігу запуску, інакше з типового (для старих запусків)."""
    step = cfg.steps.get(name)  # type: ignore[call-overload]
    if step is not None:
        return step  # type: ignore[no-any-return]
    return load_config(default_config_path()).steps[name]  # type: ignore[index]


def normalize_title(title: str) -> str:
    """Назва без регістру, початкової нумерації й зайвих пробілів."""
    folded = title.casefold().strip()
    folded = _LEADING_NUMBERING.sub("", folded)
    return " ".join(folded.split())


def title_digest(title: str) -> str:
    """Короткий хеш нормалізованої назви."""
    return hashlib.sha1(normalize_title(title).encode("utf-8")).hexdigest()[:8]


def toc_anchor(page: int, title: str) -> str:
    """Стабільний якір закладки: сторінка й хеш нормалізованої назви."""
    return f"toc:v1:{page}:{title_digest(title)}"


def _doc_node_sections(session: Session, run: PipelineRun) -> list[Section]:
    nodes = list(
        session.scalars(select(DocNode).where(DocNode.run_id == run.id).order_by(DocNode.ordinal))
    )
    by_id = {n.id: n for n in nodes}
    has_children = {n.parent_id for n in nodes if n.parent_id is not None}
    run_id = run.id

    def make_text(page_start: int, page_end: int) -> Callable[[], str]:
        def text() -> str:
            rows = session.scalars(
                select(Page.text)
                .where(
                    Page.run_id == run_id,
                    Page.page_no >= page_start,
                    Page.page_no <= page_end,
                )
                .order_by(Page.page_no)
            )
            return "\n".join(rows)

        return text

    sections: list[Section] = []
    for node in nodes:
        if node.parent_id is None:  # корінь — сама книга
            continue
        titles: list[str] = []
        cur: DocNode | None = node
        while cur is not None and cur.parent_id is not None:
            titles.append(cur.title)
            cur = by_id.get(cur.parent_id)
        sections.append(
            Section(
                anchor=f"node:{node.id}",
                title=node.title,
                path=PATH_SEP.join(reversed(titles)),
                level=node.level,
                is_leaf=node.id not in has_children,
                text=make_text(node.page_start, node.page_end),
                service=node.is_service,
            )
        )
    return sections


def _toc_sections(
    entries: list[tuple[int, str, int]], page_text: Callable[[int, int], str]
) -> list[Section]:
    """Розділи зі списку (рівень, назва, сторінка); текст — сторінки `[page; next_page)`."""
    sections: list[Section] = []
    stack: list[tuple[int, str]] = []
    for i, (level, title, page) in enumerate(entries):
        while stack and stack[-1][0] >= level:
            stack.pop()
        stack.append((level, title))
        next_page = entries[i + 1][2] if i + 1 < len(entries) else None
        is_leaf = i + 1 >= len(entries) or entries[i + 1][0] <= level
        sections.append(
            Section(
                anchor=toc_anchor(page, title),
                title=title,
                path=PATH_SEP.join(t for _, t in stack),
                level=level,
                is_leaf=is_leaf,
                text=_page_range_text(page_text, page, next_page),
            )
        )
    return sections


def _page_range_text(
    page_text: Callable[[int, int], str], page: int, next_page: int | None
) -> Callable[[], str]:
    def text() -> str:
        end = next_page if next_page is not None and next_page > page else page + 1
        return page_text(page, end)

    return text


def _pdf_sections(book: Book) -> list[Section] | None:
    path = book.source_path
    with pymupdf.open(path) as doc:
        raw = doc.get_toc(simple=True) or []
        page_count = doc.page_count
    entries = [(int(lv), str(t).strip(), max(int(pg), 1)) for lv, t, pg in raw if str(t).strip()]
    if not entries:
        return None

    def page_text(start: int, end: int) -> str:
        """Текст сторінок `[start; end)` (нумерація з 1); останній розділ — до кінця книги."""
        last = page_count + 1 if end > page_count + 1 else end
        with pymupdf.open(path) as pdf:
            return "\n".join(
                str(pdf[n - 1].get_text("text")) for n in range(start, last) if 1 <= n <= page_count
            )

    # Для останньої закладки читаємо до кінця книги.
    sections = _toc_sections(entries, page_text)
    if sections:
        last = sections[-1]
        last_page = entries[-1][2]
        sections[-1] = Section(
            anchor=last.anchor,
            title=last.title,
            path=last.path,
            level=last.level,
            is_leaf=last.is_leaf,
            text=lambda: page_text(last_page, page_count + 1),
        )
    return sections


def _epub_sections(book: Book) -> list[Section] | None:
    doc = read_epub(book.source_path)
    entries = [(e.level, e.title, e.page_no) for e in doc.toc]
    if not entries:
        return None
    by_no = {p.page_no: p.text for p in doc.pages}
    max_no = max(by_no, default=0)

    def page_text(start: int, end: int) -> str:
        return "\n".join(by_no[n] for n in range(start, min(end, max_no + 1)) if n in by_no)

    sections = _toc_sections(entries, page_text)
    if sections:
        last = sections[-1]
        last_page = entries[-1][2]
        sections[-1] = Section(
            anchor=last.anchor,
            title=last.title,
            path=last.path,
            level=last.level,
            is_leaf=last.is_leaf,
            text=lambda: page_text(last_page, max_no + 1),
        )
    return sections


def _title_key(title: str) -> str:
    """Назва без регістру, «ё» й розділових знаків: «Часть I.» і «Часть I» — те саме."""
    t = _NON_ALNUM.sub(" ", title.casefold().replace("ё", "е"))
    return " ".join(t.split())


def _technical(sec: Section, later_top: set[str], top: int) -> bool:
    if sec.service:
        return True
    # Сторінку змісту дерево іноді розбирає як розділи: верхній розділ, назва якого
    # повторюється далі в книзі, — копія зі змісту, справжній розділ іде пізніше.
    return sec.level == top and _title_key(sec.title) in later_top


def teaching_sections(sections: list[Section]) -> list[Section]:
    """Розділи без службових (позначка моделі `Section.service`) і без копій зі змісту.

    Відкинутий розділ іде разом із підрозділами. Якщо відкинуто б усе — список без змін.
    """
    top = min((s.level for s in sections), default=1)
    seen_after: list[set[str]] = []
    acc: set[str] = set()
    for sec in reversed(sections):
        seen_after.append(set(acc))
        if sec.level == top:
            acc.add(_title_key(sec.title))
    seen_after.reverse()

    kept: list[Section] = []
    skip_below: int | None = None
    for sec, later_top in zip(sections, seen_after, strict=True):
        if skip_below is not None and sec.level > skip_below:
            continue
        skip_below = None
        if _technical(sec, later_top, top):
            skip_below = sec.level
            continue
        kept.append(sec)
    return kept or sections


def load_sections(session: Session, run: PipelineRun, book: Book) -> list[Section] | None:
    """Розділи книги в її порядку; `None` — зміст ще недоступний (`not_ready`).

    Спершу дерево запуску (`doc_nodes`), поки його немає — закладки PDF чи навігація EPUB.
    Службові розділи й копії зі змісту відкинуто (`teaching_sections`).
    PDF читаємо лише через `get_toc` і текст потрібних сторінок (без повного `read_pdf`).
    """
    sections = _doc_node_sections(session, run)
    if not sections:
        if book.format == "pdf":
            sections = _pdf_sections(book) or []
        elif book.format == "epub":
            sections = _epub_sections(book) or []
    return teaching_sections(sections) if sections else None
