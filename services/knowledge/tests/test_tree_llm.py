"""Тести структури книги light-моделлю: кандидати, перевірка відповіді, стратегія llm."""

from __future__ import annotations

from al.ingest.model import Line, PageText, RawDocument
from al.tree import build_tree
from al.tree_llm import (
    Candidate,
    HeadingOut,
    TreeStructureOut,
    assemble,
    contents_text,
    heading_candidates,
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


def test_contents_text_found_by_heading() -> None:
    doc = _doc()
    assert contents_text(doc) == ""
    doc.pages.append(_page(4, [("ЗМІСТ", 12.0, True), ("§ 2 Депортації ..... 18", 10.7, False)]))
    assert "§ 2 Депортації" in contents_text(doc)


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
