"""Тести побудови дерева документа (toc, headings, volume)."""

from __future__ import annotations

from al.ingest.model import Line, PageText, RawDocument, TocEntry
from al.tree import build_tree, iter_leaves


def test_tree_from_toc_preserves_levels_and_covers_all_chars() -> None:
    doc = RawDocument(
        format="pdf",
        title="Історія",
        language="uk",
        pages=[
            PageText(
                page_no=1,
                text="Розділ 1\n1.1 Підрозділ А\nТекст підрозділу А.",
                lines=[],
            ),
            PageText(
                page_no=2,
                text="1.2 Підрозділ Б\nТекст підрозділу Б.",
                lines=[],
            ),
            PageText(
                page_no=3,
                text="Розділ 2\nТекст другого розділу.",
                lines=[],
            ),
        ],
        toc=[
            TocEntry(level=1, title="Розділ 1", page_no=1),
            TocEntry(level=2, title="1.1 Підрозділ А", page_no=1),
            TocEntry(level=2, title="1.2 Підрозділ Б", page_no=2),
            TocEntry(level=1, title="Розділ 2", page_no=3),
        ],
    )
    res = build_tree(doc)
    assert res.strategy == "toc"
    assert len(res.root.children) == 2
    ch1, ch2 = res.root.children
    assert ch1.page_start == 1
    assert ch1.page_end == 2
    assert ch2.page_start == 3
    assert ch2.page_end == 3
    assert len(ch1.children) == 2
    assert ch1.children[0].page_end == 1

    leaves = iter_leaves(res.root)
    assert sum(leaf.char_end - leaf.char_start for leaf in leaves) == len(res.full_text)


def test_tree_from_headings_without_toc() -> None:
    doc = RawDocument(
        format="pdf",
        title="Без змісту",
        language="uk",
        toc=[],
        pages=[
            PageText(
                page_no=1,
                text="Перший розділ\nАбзац звичайного тексту на сторінці один.\nЩе один рядок.",
                lines=[
                    Line("Перший розділ", font_size=18.0, bold=True),
                    Line("Абзац звичайного тексту на сторінці один.", font_size=12.0, bold=False),
                    Line("Ще один рядок.", font_size=12.0, bold=False),
                ],
            ),
            PageText(
                page_no=2,
                text="Другий розділ\nЗвичайний текст на сторінці два.\nПродовження тексту.",
                lines=[
                    Line("Другий розділ", font_size=18.0, bold=True),
                    Line("Звичайний текст на сторінці два.", font_size=12.0, bold=False),
                    Line("Продовження тексту.", font_size=12.0, bold=False),
                ],
            ),
        ],
    )
    res = build_tree(doc)
    assert res.strategy == "headings"
    assert len(res.root.children) == 2
    leaves = iter_leaves(res.root)
    assert sum(leaf.char_end - leaf.char_start for leaf in leaves) == len(res.full_text)


def test_tree_from_volume_9000_words() -> None:
    para = " ".join(["слово"] * 300)
    pages = [
        PageText(
            page_no=i + 1,
            text="\n\n".join([para] * 10),
            lines=[Line(para, font_size=12.0, bold=False)],
        )
        for i in range(3)
    ]
    doc = RawDocument(format="pdf", title="Велика книга", language="uk", toc=[], pages=pages)
    res = build_tree(doc, volume_words=3000)
    assert res.strategy == "volume"
    leaves = iter_leaves(res.root)
    assert len(leaves) == 3
    assert sum(leaf.char_end - leaf.char_start for leaf in leaves) == len(res.full_text)


def test_headings_ignore_decorative_cover_sizes() -> None:
    """Великі шрифти обкладинки (1–2 сторінки) не забирають верхні рівні дерева."""
    body = "Звичайний текст параграфа про події."
    pages = [
        PageText(
            page_no=1,
            text="Історія\nУкраїни",
            lines=[
                Line("Історія", font_size=70.0, bold=True),
                Line("України", font_size=46.0, bold=True),
            ],
        )
    ]
    for i in range(2, 6):
        pages.append(
            PageText(
                page_no=i,
                text=f"§ {i} Параграф {i}\n{body}\n{body}",
                lines=[
                    Line(f"§ {i} Параграф {i}", font_size=36.0, bold=True),
                    Line(body, font_size=10.0, bold=False),
                    Line(body, font_size=10.0, bold=False),
                ],
            )
        )
    doc = RawDocument(format="pdf", title="Підручник", language="uk", toc=[], pages=pages)
    res = build_tree(doc)
    assert res.strategy == "headings"
    titles = [c.title for c in res.root.children]
    assert titles == [f"§ {i} Параграф {i}" for i in range(2, 6)]
    assert all(c.level == 1 for c in res.root.children)
