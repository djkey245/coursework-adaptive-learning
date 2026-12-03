"""Читання EPUB через ebooklib + BeautifulSoup4."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import ebooklib
from bs4 import BeautifulSoup
from ebooklib import epub

from al.ingest.lang import detect_language
from al.ingest.model import Line, PageText, RawDocument, TocEntry

_HEADING_SIZES = {"h1": 24.0, "h2": 20.0, "h3": 16.0, "h4": 14.0}


def _normalize_href(href: str) -> str:
    return href.split("#", 1)[0].lstrip("./")


def _extract_html_lines(html_bytes: bytes) -> list[Line]:
    soup = BeautifulSoup(html_bytes, "lxml")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()

    lines: list[Line] = []
    body = soup.body or soup
    block_tags = body.find_all(["h1", "h2", "h3", "h4", "p", "li", "blockquote"])
    if block_tags:
        for tag in block_tags:
            # Не дублюємо вкладені теги, якщо є прямий текст у батьківському.
            text = " ".join(tag.get_text(" ", strip=True).split())
            if not text:
                continue
            tag_name = tag.name.lower()
            font_size = _HEADING_SIZES.get(tag_name, 12.0)
            bold = tag_name in _HEADING_SIZES
            lines.append(Line(text=text, font_size=font_size, bold=bold))
    else:
        for raw_line in body.get_text("\n").splitlines():
            text = " ".join(raw_line.split())
            if text:
                lines.append(Line(text=text, font_size=12.0, bold=False))
    return lines


def _flatten_toc(items: Any, href_to_page: dict[str, int], level: int = 1) -> list[TocEntry]:
    entries: list[TocEntry] = []
    if not items:
        return entries
    if not isinstance(items, (list, tuple)):
        items = [items]
    for item in items:
        if isinstance(item, tuple) and len(item) == 2:
            section, children = item
            entries.extend(_flatten_toc([section], href_to_page, level))
            entries.extend(_flatten_toc(children, href_to_page, level + 1))
        elif hasattr(item, "href") and hasattr(item, "title"):
            norm = _normalize_href(str(item.href or ""))
            page_no = href_to_page.get(norm)
            if page_no is None:
                # Спробуємо збіг за базовим ім'ям файлу
                base = Path(norm).name
                page_no = next(
                    (p for k, p in href_to_page.items() if Path(k).name == base),
                    1,
                )
            title = str(item.title or "").strip()
            if title:
                entries.append(TocEntry(level=level, title=title, page_no=page_no))
    return entries


def read_epub(path: Path | str) -> RawDocument:
    """Зчитує EPUB у RawDocument (1 елемент spine = 1 сторінка)."""
    epub_path = Path(path)
    book = epub.read_epub(str(epub_path))

    spine_ids = [item_id for item_id, _linear in book.spine]
    items_by_id = {item.get_id(): item for item in book.get_items_of_type(ebooklib.ITEM_DOCUMENT)}

    pages: list[PageText] = []
    href_to_page: dict[str, int] = {}
    for item_id in spine_ids:
        item = items_by_id.get(item_id)
        if item is None:
            continue
        lines = _extract_html_lines(item.get_content())
        text = "\n".join(line.text for line in lines)
        if not text.strip():
            # Навігаційні або порожні обкладинки без тексту пропускаємо лише якщо зовсім порожні
            pass
        page_no = len(pages) + 1
        pages.append(PageText(page_no=page_no, text=text, lines=lines))
        href = _normalize_href(item.get_name() or "")
        if href:
            href_to_page[href] = page_no

    toc = _flatten_toc(book.toc, href_to_page)
    titles = book.get_metadata("DC", "title")
    title = titles[0][0].strip() if titles and titles[0] else epub_path.stem
    lang = detect_language([p.text for p in pages])
    return RawDocument(
        format="epub",
        title=title,
        pages=pages,
        toc=toc,
        language=lang,
    )
