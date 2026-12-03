"""Тести читання PDF (PyMuPDF)."""

from __future__ import annotations

from pathlib import Path

import pymupdf

from al.ingest.pdf import read_pdf


def _make_sample_pdf(path: Path) -> None:
    doc = pymupdf.open()
    p1 = doc.new_page()
    p1.insert_htmlbox(
        (72, 72, 520, 400),
        '<p style="font-size:18pt"><b>Розділ 1. Хмельниччина</b></p>'
        '<p style="font-size:12pt">Національно-визвольна війна українського народу під проводом Богдана Хмельницького почалася у 1648 році.</p>',
    )
    p2 = doc.new_page()
    p2.insert_htmlbox(
        (72, 72, 520, 400),
        '<p style="font-size:12pt">Битва під Жовтими Водами стала першою великою перемогою козацького війська навесні 1648 року.</p>',
    )
    p3 = doc.new_page()
    p3.insert_htmlbox(
        (72, 72, 520, 400),
        '<p style="font-size:18pt"><b>Розділ 2. Переяславська рада</b></p>'
        '<p style="font-size:12pt">У січні 1654 року в Переяславі відбулася козацька рада щодо союзу з Московським царством.</p>',
    )
    doc.set_toc([[1, "Розділ 1. Хмельниччина", 1], [1, "Розділ 2. Переяславська рада", 3]])
    doc.save(str(path))
    doc.close()


def test_read_pdf_pages_toc_font_and_ukrainian(tmp_path: Path) -> None:
    pdf_path = tmp_path / "book.pdf"
    _make_sample_pdf(pdf_path)

    raw = read_pdf(pdf_path)
    assert raw.format == "pdf"
    assert len(raw.pages) == 3
    assert len(raw.toc) == 2
    assert raw.toc[0].title == "Розділ 1. Хмельниччина"
    assert raw.toc[1].page_no == 3
    assert raw.language == "uk"
    assert any(abs(line.font_size - 18.0) < 0.5 for line in raw.pages[0].lines)
