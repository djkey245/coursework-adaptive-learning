"""Тести структури книги light-моделлю: кандидати, перевірка відповіді, стратегія llm."""

from __future__ import annotations

from al.ingest.model import Line, PageText, RawDocument
from al.tree import build_tree
from al.tree_llm import (
    Candidate,
    ContentsPagesOut,
    HeadingOut,
    ServiceNode,
    ServiceNodesOut,
    TreeStructureOut,
    assemble,
    contents_pages,
    contents_text,
    heading_candidates,
    service_node_ids,
    structure_entries,
)

BODY = "Звичайний рядок основного тексту підручника, досить довгий для ваги."


def _page(no: int, lines: list[tuple[str, float, bool]]) -> PageText:
    ls = [Line(text=t, font_size=s, bold=b) for t, s, b in lines]
    return PageText(page_no=no, text="\n".join(t for t, _s, _b in lines), lines=ls)


def _doc() -> RawDocument:
    pages = [
        _page(1, [("Віталій Власов", 18.0, True), ("Підручник для 11 класу", 18.0, False)]),
        _page(
            2,
            [
                ("Р О З Д І Л 1", 20.0, True),
                ("§ 2", 36.0, False),
                ("Депортації українців.", 14.0, True),
            ]
            + [(BODY, 10.7, False)] * 6
            + [("1. Обмін населенням між Польщею", 12.0, True), ("і УРСР", 12.0, True)]
            + [(BODY, 10.7, False)] * 6,
        ),
        _page(3, [(BODY, 10.7, False)] * 8 + [("2. Акція «Вісла»", 12.0, True)]),
    ]
    return RawDocument(format="pdf", title="Історія", language="uk", pages=pages, toc=[])


def _bounds(doc: RawDocument) -> dict[int, tuple[int, int]]:
    bounds, cursor = {}, 0
    for p in doc.pages:
        bounds[p.page_no] = (cursor, cursor + len(p.text))
        cursor += len(p.text) + 2
    return bounds


def test_candidates_are_lines_larger_than_body() -> None:
    doc = _doc()
    texts = [c.text for c in heading_candidates(doc, _bounds(doc))]
    assert texts == [
        "Віталій Власов",
        "Підручник для 11 класу",
        "Р О З Д І Л 1",
        "§ 2",
        "Депортації українців.",
        "1. Обмін населенням між Польщею",
        "і УРСР",
        "2. Акція «Вісла»",
    ]


def test_assemble_merges_lines_unspaces_and_drops_bad_ids() -> None:
    doc = _doc()
    cands = heading_candidates(doc, _bounds(doc))
    out = TreeStructureOut(
        headings=[
            HeadingOut(ids=[3, 4], level=2),
            HeadingOut(ids=[2], level=1),
            HeadingOut(ids=[5, 6, 99], level=3),
            HeadingOut(ids=[6], level=3),  # уже використаний рядок
            HeadingOut(ids=[7], level=9),  # рівень обмежується
        ]
    )
    entries = assemble(out, cands)
    assert [(lvl, title, page) for lvl, title, page, _ in entries] == [
        (1, "РОЗДІЛ 1", 2),
        (2, "§ 2 Депортації українців.", 2),
        (3, "1. Обмін населенням між Польщею і УРСР", 2),
        (4, "2. Акція «Вісла»", 3),
    ]


def test_build_tree_uses_llm_structure_without_bookmarks() -> None:
    doc = _doc()
    prompts: list[str] = []

    def ask(prompt: str) -> TreeStructureOut:
        prompts.append(prompt)
        return TreeStructureOut(
            headings=[
                HeadingOut(ids=[2], level=1),
                HeadingOut(ids=[3, 4], level=2),
                HeadingOut(ids=[5, 6], level=3),
                HeadingOut(ids=[7], level=3),
            ]
        )

    def structure(d, bounds):  # type: ignore[no-untyped-def]
        return structure_entries(d, bounds, ask, lambda **v: "{candidates}".format(**v))

    result = build_tree(doc, structure=structure)
    assert result.strategy == "llm"
    assert "2 | 2 | 20 | ж | Р О З Д І Л 1" in prompts[0]
    part = result.root.children[0]
    assert part.title == "РОЗДІЛ 1"
    para = part.children[0]
    assert para.title == "§ 2 Депортації українців."
    assert [c.title for c in para.children] == [
        "1. Обмін населенням між Польщею і УРСР",
        "2. Акція «Вісла»",
    ]
    assert para.children[1].page_start == 3


def test_build_tree_falls_back_to_headings_when_llm_returns_nothing() -> None:
    doc = _doc()

    def structure(d, bounds):  # type: ignore[no-untyped-def]
        return []

    assert build_tree(doc, structure=structure).strategy == "headings"


def test_candidates_follow_page_position_not_stream_order() -> None:
    # Потік PDF: «§ 7» раніше, хоча «РОЗДІЛ 2» і його назва надруковані вище.
    lines = [
        Line(text="§ 7 Суспільно-політичне становище", font_size=36.0, bold=True, y=208.0),
        Line(text=BODY, font_size=10.7, bold=False, y=300.0),
        Line(text="Р О З Д І Л 2", font_size=20.0, bold=True, y=167.0),
        Line(text="Україна в умовах десталінізації", font_size=17.0, bold=False, y=99.0),
    ] + [Line(text=BODY, font_size=10.7, bold=False, y=400.0)] * 6
    page = PageText(page_no=1, text="\n".join(ln.text for ln in lines), lines=lines)
    doc = RawDocument(format="pdf", title="t", language="uk", pages=[page], toc=[])
    cands = heading_candidates(doc, _bounds(doc))
    assert [c.text for c in cands] == [
        "Україна в умовах десталінізації",
        "Р О З Д І Л 2",
        "§ 7 Суспільно-політичне становище",
    ]
    assert cands[0].char_start == cands[1].char_start == cands[2].char_start == 0
    out = TreeStructureOut(headings=[HeadingOut(ids=[0, 1], level=1), HeadingOut(ids=[2], level=2)])
    assert [t for _l, t, _p, _s in assemble(out, cands)] == [
        "РОЗДІЛ 2 Україна в умовах десталінізації",
        "§ 7 Суспільно-політичне становище",
    ]


def test_assemble_splits_headings_the_model_glued_together() -> None:
    def cand(i: int, page: int, text: str, y: float, size: float = 12.0) -> Candidate:
        return Candidate(i, page, size, True, text, i * 10, y)

    cands = [
        cand(0, 5, "1. Освіта й наука", 100.0),
        cand(1, 5, "2. Література", 400.0),
        cand(2, 6, "Project Attributes", 100.0),
        cand(3, 7, "Project Characteristics", 100.0),
        cand(4, 8, "Initiation Phase", 100.0),
        cand(5, 8, "Planning Phase", 300.0),
        cand(6, 9, "1. Обмін населенням між Польщею", 100.0),
        cand(7, 9, "і УРСР", 114.0),
    ]
    out = TreeStructureOut(
        headings=[
            HeadingOut(ids=[0, 1], level=3),
            HeadingOut(ids=[2, 3], level=2),
            HeadingOut(ids=[4, 5], level=2),
            HeadingOut(ids=[6, 7], level=3),
        ]
    )
    assert [t for _l, t, _p, _s in assemble(out, cands)] == [
        "1. Освіта й наука",
        "2. Література",
        "Project Attributes",
        "Project Characteristics",
        "Initiation Phase",
        "Planning Phase",
        "1. Обмін населенням між Польщею і УРСР",
    ]


def _contents_doc() -> RawDocument:
    """Короткий зміст, повний на двох сторінках, далі текст; без слова «зміст» у назвах."""
    toc_lines = [("Часть I. Механизм изменений", 12.0, True), ("23", 12.0, False)]
    toc_lines += [("Глава 1. Изменения в коде", 12.0, False), ("25", 12.0, False)]
    full = [(f"Раздел {i} про изменения", 12.0, False) for i in range(8)]
    full = [x for row in full for x in (row, (str(30 + len(row[0])), 10.7, False))]
    pages = [
        _page(1, toc_lines),
        _page(2, full),
        _page(3, full),
        _page(4, [("Часть I. Механизм изменений", 20.0, True)] + [(BODY, 10.7, False)] * 30),
        _page(5, [("Глава 1. Изменения в коде", 16.0, True)] + [(BODY, 10.7, False)] * 30),
    ]
    return RawDocument(format="pdf", title="К", language="ru", pages=pages, toc=[])


def _render(**v: str) -> str:
    return v["pages"]


def test_contents_pages_from_model_keep_only_shown_pages() -> None:
    doc = _contents_doc()
    seen: list[str] = []

    def ask(prompt: str) -> ContentsPagesOut:
        seen.append(prompt)
        return ContentsPagesOut(pages=[3, 1, 2, 99])

    assert contents_pages(doc, ask, _render) == [1, 2, 3]
    assert "=== сторінка 1 ===" in seen[0] and "=== сторінка 5 ===" in seen[0]


def test_contents_pages_extend_past_shown_window(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Зміст довший за показані перші сторінки: продовження береться за номерами сторінок."""
    import al.tree_llm as t

    monkeypatch.setattr(t, "CONTENTS_HEAD_PAGES", 2)
    monkeypatch.setattr(t, "CONTENTS_TAIL_PAGES", 1)
    doc = _contents_doc()
    got = t.contents_pages(doc, lambda _p: ContentsPagesOut(pages=[1, 2]), _render)
    assert got == [1, 2, 3]


def test_contents_pages_empty_when_model_finds_none() -> None:
    assert contents_pages(_contents_doc(), lambda _p: ContentsPagesOut(), _render) == []


def test_candidates_skip_contents_pages() -> None:
    doc = _contents_doc()
    cands = heading_candidates(doc, _bounds(doc), {1, 2, 3})
    assert [(c.page, c.text) for c in cands] == [
        (4, "Часть I. Механизм изменений"),
        (5, "Глава 1. Изменения в коде"),
    ]


def test_contents_text_joins_given_pages() -> None:
    text = contents_text(_contents_doc(), [1, 2])
    assert "Часть I. Механизм" in text and "Раздел 7" in text
    assert BODY not in text


def test_service_node_ids_from_model_keep_listed_only() -> None:
    nodes = [
        ServiceNode(0, 1, "Предисловие", 13, 14, "Эта книга о…"),
        ServiceNode(1, 1, "Часть I", 23, 74, "Изменения в коде…"),
        ServiceNode(2, 2, "Часть I › Глава 1", 25, 30, ""),
    ]
    seen: list[str] = []

    def ask(prompt: str) -> ServiceNodesOut:
        seen.append(prompt)
        return ServiceNodesOut(ids=[0, 7])

    assert service_node_ids(nodes, ask, lambda **v: v["nodes"]) == {0}
    assert "0 | 1 | Предисловие | 13–14 | Эта книга о…" in seen[0]
    assert "2 | 2 | Часть I › Глава 1 | 25–30 | " in seen[0]
    assert service_node_ids([], ask, lambda **v: v["nodes"]) == set()
