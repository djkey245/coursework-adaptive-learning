"""Читання PDF через PyMuPDF зі збереженням рядків, шрифтів і закладок."""

from __future__ import annotations

from pathlib import Path

import pymupdf

from al.ingest.furniture import strip_page_furniture
from al.ingest.lang import detect_language
from al.ingest.model import Line, PageText, RawDocument, TocEntry
from al.quotes import clean_text


def read_pdf(path: Path | str) -> RawDocument:
    """Зчитує PDF у RawDocument."""
    pdf_path = Path(path)
    doc = pymupdf.open(pdf_path)
    try:
        page_lines: list[list[Line]] = []
        for page in doc:
            page_dict = page.get_text("dict")
            lines: list[Line] = []
            for block in page_dict.get("blocks", []):
                if block.get("type", 0) != 0:
                    continue
                for line_dict in block.get("lines", []):
                    spans = line_dict.get("spans", [])
                    if not spans:
                        continue
                    line_text = "".join(s.get("text", "") for s in spans).strip()
                    if not line_text:
                        continue
                    # Беремо найбільший розмір шрифту в рядку та ознаку жирності.
                    max_size = max(float(s.get("size", 0.0)) for s in spans)
                    is_bold = any(
                        bool(int(s.get("flags", 0)) & 16)
                        or "bold" in str(s.get("font", "")).lower()
                        for s in spans
                    )
                    lines.append(
                        Line(
                            text=line_text,
                            font_size=max_size,
                            bold=is_bold,
                            x=float(line_dict.get("bbox", (0, 0, 0, 0))[0]),
                            y=float(line_dict.get("bbox", (0, 0, 0, 0))[1]),
                        )
                    )
            page_lines.append(lines)
        pages = [
            PageText(
                page_no=idx,
                text=clean_text("\n".join(line.text for line in lines)),
                lines=lines,
            )
            for idx, lines in enumerate(strip_page_furniture(page_lines), start=1)
        ]

        raw_toc = doc.get_toc(simple=True) or []
        toc = [
            TocEntry(level=int(lvl), title=str(title).strip(), page_no=max(1, int(pno)))
            for lvl, title, pno in raw_toc
            if str(title).strip()
        ]
        meta_title = (doc.metadata or {}).get("title") or ""
        title = meta_title.strip() or pdf_path.stem
        lang = detect_language([p.text for p in pages])
        return RawDocument(
            format="pdf",
            title=title,
            pages=pages,
            toc=toc,
            language=lang,
        )
    finally:
        doc.close()
