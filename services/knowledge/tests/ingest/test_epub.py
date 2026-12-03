"""Тести читання EPUB (ebooklib + BeautifulSoup4)."""

from __future__ import annotations

from pathlib import Path

from ebooklib import epub

from al.ingest.epub import read_epub


def _make_french_epub(path: Path) -> None:
    book = epub.EpubBook()
    book.set_identifier("hrushevsky-fr-test")
    book.set_title("Abrégé de l'histoire de l'Ukraine")
    book.set_language("fr")

    c1 = epub.EpubHtml(title="Chapitre 1", file_name="chap1.xhtml", lang="fr")
    c1.content = (
        "<html><body><h1>Chapitre 1. Les origines</h1>"
        "<p>L'histoire de l'Ukraine commence dans les vastes plaines d'Europe orientale, "
        "où les peuples anciens ont fondé de nombreuses cités et développé le commerce.</p>"
        "</body></html>"
    )
    c2 = epub.EpubHtml(title="Chapitre 2", file_name="chap2.xhtml", lang="fr")
    c2.content = (
        "<html><body><h1>Chapitre 2. La Rus' de Kyiv</h1>"
        "<p>Au Moyen Âge, Kyiv est devenue le centre politique, culturel et religieux "
        "d'un grand État européen qui entretenait des liens avec Byzance.</p>"
        "</body></html>"
    )

    book.add_item(c1)
    book.add_item(c2)
    book.toc = (
        epub.Link("chap1.xhtml", "Chapitre 1. Les origines", "c1"),
        epub.Link("chap2.xhtml", "Chapitre 2. La Rus' de Kyiv", "c2"),
    )
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = [c1, c2]
    epub.write_epub(str(path), book)


def test_read_epub_chapters_toc_and_french_language(tmp_path: Path) -> None:
    epub_path = tmp_path / "fr.epub"
    _make_french_epub(epub_path)

    raw = read_epub(epub_path)
    assert raw.format == "epub"
    assert len(raw.pages) == 2
    assert len(raw.toc) == 2
    assert raw.toc[0].page_no == 1
    assert raw.toc[1].page_no == 2
    assert raw.language == "fr"
