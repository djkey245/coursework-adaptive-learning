"""Побудова дерева документа: TOC -> структура моделлю -> заголовки за шрифтом -> обсяг."""

from __future__ import annotations

import re
import statistics
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

from al.ingest.model import RawDocument

Strategy = Literal["toc", "llm", "headings", "volume"]
# Структура книги від моделі: (doc, межі тексту сторінок) -> (level, title, page, char_start).
StructureBuilder = Callable[
    [RawDocument, dict[int, tuple[int, int]]], list[tuple[int, str, int, int]]
]


@dataclass
class TreeNode:
    title: str
    level: int
    page_start: int
    page_end: int
    char_start: int
    char_end: int
    children: list[TreeNode] = field(default_factory=list)


@dataclass
class TreeResult:
    root: TreeNode
    strategy: Strategy
    full_text: str
    page_spans: list[tuple[int, int, int]]


def _build_full_text_and_page_spans(
    doc: RawDocument,
) -> tuple[str, list[tuple[int, int, int]], dict[int, tuple[int, int]]]:
    parts: list[str] = []
    page_spans: list[tuple[int, int, int]] = []
    page_text_bounds: dict[int, tuple[int, int]] = {}
    cursor = 0
    for idx, page in enumerate(doc.pages):
        parts.append(page.text)
        text_end = cursor + len(page.text)
        page_text_bounds[page.page_no] = (cursor, text_end)
        sep_len = 2 if idx < len(doc.pages) - 1 else 0
        page_spans.append((page.page_no, cursor, text_end + sep_len))
        cursor = text_end + sep_len
    return "\n\n".join(parts), page_spans, page_text_bounds


def _page_for_char(char_pos: int, page_spans: list[tuple[int, int, int]], default_page: int) -> int:
    for page_no, start, end in page_spans:
        if start <= char_pos < end:
            return page_no
    if page_spans and char_pos >= page_spans[-1][2]:
        return page_spans[-1][0]
    return default_page


def _finalize_hierarchy(
    entries: list[tuple[int, str, int, int]],
    doc: RawDocument,
    full_text: str,
    page_spans: list[tuple[int, int, int]],
) -> TreeNode:
    first_page = doc.pages[0].page_no if doc.pages else 1
    last_page = doc.pages[-1].page_no if doc.pages else 1
    total_len = len(full_text)

    root = TreeNode(
        title=doc.title,
        level=0,
        page_start=first_page,
        page_end=last_page,
        char_start=0,
        char_end=total_len,
    )

    stack: list[TreeNode] = [root]
    for level, title, page_no, char_start in entries:
        clamped_level = max(1, level)
        while len(stack) > 1 and stack[-1].level >= clamped_level:
            stack.pop()
        node = TreeNode(
            title=title,
            level=clamped_level,
            page_start=page_no,
            page_end=last_page,
            char_start=max(0, min(char_start, total_len)),
            char_end=total_len,
        )
        stack[-1].children.append(node)
        stack.append(node)

    def _assign_bounds(node: TreeNode) -> None:
        if not node.children:
            return
        # Перший нащадок забирає початок батька, щоб листи неперервно покривали 0..total_len.
        node.children[0].char_start = node.char_start
        for i, child in enumerate(node.children):
            if i + 1 < len(node.children):
                nxt = node.children[i + 1]
                child.char_end = max(child.char_start, nxt.char_start)
                child.page_end = (
                    nxt.page_start - 1 if nxt.page_start > child.page_start else child.page_start
                )
            else:
                child.char_end = node.char_end
                child.page_end = node.page_end
            _assign_bounds(child)

    _assign_bounds(root)
    return root


def _build_from_toc(
    doc: RawDocument,
    full_text: str,
    page_spans: list[tuple[int, int, int]],
    page_text_bounds: dict[int, tuple[int, int]],
) -> TreeNode:
    entries: list[tuple[int, str, int, int]] = []
    prev_char = 0
    for item in doc.toc:
        bounds = page_text_bounds.get(item.page_no)
        if bounds is None:
            p_start = prev_char
            p_end = len(full_text)
        else:
            p_start, p_end = bounds
        search_from = max(p_start, prev_char)
        found = full_text.find(item.title, search_from, p_end)
        if found == -1:
            found = full_text.lower().find(item.title.lower(), search_from, p_end)
        char_start = found if found != -1 else search_from
        prev_char = char_start
        entries.append((item.level, item.title, item.page_no, char_start))
    return _finalize_hierarchy(entries, doc, full_text, page_spans)


# Розмір шрифту вважається заголовком, якщо трапляється щонайменше на стількох сторінках.
MIN_HEADING_PAGES = 3


def _detect_headings(
    doc: RawDocument,
    page_text_bounds: dict[int, tuple[int, int]],
) -> list[tuple[int, str, int, int]]:
    sizes: list[float] = []
    for page in doc.pages:
        for line in page.lines:
            if line.text.strip():
                sizes.append(line.font_size)
    if not sizes:
        return []
    median_size = statistics.median(sizes)
    threshold = median_size * 1.2

    candidates: list[tuple[float, str, int, int]] = []
    for page in doc.pages:
        p_start, _ = page_text_bounds[page.page_no]
        cursor = p_start
        for line in page.lines:
            text = line.text.strip()
            if not text:
                continue
            if len(text) <= 120 and line.font_size >= threshold:
                candidates.append((round(line.font_size, 1), text, page.page_no, cursor))
            cursor += len(line.text) + 1

    # Декоративні розміри — великі шрифти лише на 1–2 сторінках (обкладинка, титул,
    # задня обкладинка). Якщо їх лишити, вони забирають верхні рівні, і вся книга
    # опиняється під одним вузлом (підручник історії 11 кл., експеримент 05).
    pages_by_size: dict[float, set[int]] = {}
    for sz, _text, page_no, _start in candidates:
        pages_by_size.setdefault(sz, set()).add(page_no)
    structural = {sz for sz, pages in pages_by_size.items() if len(pages) >= MIN_HEADING_PAGES}
    if structural:
        candidates = [c for c in candidates if c[0] in structural]

    if not candidates:
        return []

    distinct_sizes = sorted({c[0] for c in candidates}, reverse=True)
    size_to_level = {sz: min(3, idx + 1) for idx, sz in enumerate(distinct_sizes)}
    return [
        (size_to_level[sz], text, page_no, char_start)
        for sz, text, page_no, char_start in candidates
    ]


def _build_from_volume(
    doc: RawDocument,
    full_text: str,
    page_spans: list[tuple[int, int, int]],
    volume_words: int,
) -> TreeNode:
    first_page = doc.pages[0].page_no if doc.pages else 1
    last_page = doc.pages[-1].page_no if doc.pages else 1
    total_len = len(full_text)
    root = TreeNode(
        title=doc.title,
        level=0,
        page_start=first_page,
        page_end=last_page,
        char_start=0,
        char_end=total_len,
    )
    if total_len == 0:
        return root

    # Виділяємо абзаци разом із проміжками між ними, щоб покрити весь full_text без дірок.
    matches = list(re.finditer(r"\S[\s\S]*?(?=\n\s*\n|\Z)", full_text))
    if not matches:
        root.children.append(
            TreeNode(
                title="Частина 1",
                level=1,
                page_start=first_page,
                page_end=last_page,
                char_start=0,
                char_end=total_len,
            )
        )
        return root

    para_spans: list[tuple[int, int, int]] = []
    for idx, m in enumerate(matches):
        start = 0 if idx == 0 else m.start()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else total_len
        words = len(m.group(0).split())
        para_spans.append((start, end, words))

    leaves: list[TreeNode] = []
    cur_start = 0
    cur_words = 0
    for idx, (p_start, _p_end, p_words) in enumerate(para_spans):
        if cur_words > 0 and cur_words + p_words > volume_words:
            prev_end = para_spans[idx - 1][1]
            leaves.append(
                TreeNode(
                    title=f"Частина {len(leaves) + 1}",
                    level=1,
                    page_start=_page_for_char(cur_start, page_spans, first_page),
                    page_end=_page_for_char(max(cur_start, prev_end - 1), page_spans, last_page),
                    char_start=cur_start,
                    char_end=prev_end,
                )
            )
            cur_start = p_start
            cur_words = 0
        cur_words += p_words

    leaves.append(
        TreeNode(
            title=f"Частина {len(leaves) + 1}",
            level=1,
            page_start=_page_for_char(cur_start, page_spans, first_page),
            page_end=_page_for_char(max(cur_start, total_len - 1), page_spans, last_page),
            char_start=cur_start,
            char_end=total_len,
        )
    )
    root.children = leaves
    return root


def iter_leaves(node: TreeNode) -> list[TreeNode]:
    """Повертає всі листи дерева в порядку обходу зліва направо."""
    if not node.children:
        return [node]
    leaves: list[TreeNode] = []
    for child in node.children:
        leaves.extend(iter_leaves(child))
    return leaves


def build_tree(
    doc: RawDocument,
    *,
    volume_words: int = 3000,
    structure: StructureBuilder | None = None,
    use_toc: bool = True,
) -> TreeResult:
    """Будує дерево документа за стратегіями: toc -> llm -> headings -> volume."""
    full_text, page_spans, page_text_bounds = _build_full_text_and_page_spans(doc)

    if use_toc and doc.toc:
        root = _build_from_toc(doc, full_text, page_spans, page_text_bounds)
        return TreeResult(root=root, strategy="toc", full_text=full_text, page_spans=page_spans)

    if structure is not None:
        entries = structure(doc, page_text_bounds)
        if entries:
            root = _finalize_hierarchy(entries, doc, full_text, page_spans)
            return TreeResult(root=root, strategy="llm", full_text=full_text, page_spans=page_spans)

    headings = _detect_headings(doc, page_text_bounds)
    if headings:
        root = _finalize_hierarchy(headings, doc, full_text, page_spans)
        return TreeResult(
            root=root, strategy="headings", full_text=full_text, page_spans=page_spans
        )

    root = _build_from_volume(doc, full_text, page_spans, volume_words)
    return TreeResult(root=root, strategy="volume", full_text=full_text, page_spans=page_spans)
