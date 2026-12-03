"""Тести прибирання колонтитулів і номерів сторінок."""

from al.ingest.furniture import strip_page_furniture
from al.ingest.model import Line

WORDS = ["альфа", "бета", "гама", "дельта", "епсилон", "зета", "ета", "тета", "йота", "капа"]


def _page(*texts: str) -> list[Line]:
    return [Line(text=t, font_size=10.0, bold=False) for t in texts]


def test_strips_repeated_edge_lines_and_page_numbers() -> None:
    pages = [
        _page(f"{200 + i} Розділ 5", f"Текст про {WORDS[i]}.", f"Ще {WORDS[i]}.", str(200 + i))
        for i in range(10)
    ]
    out = strip_page_furniture(pages)
    assert [line.text for line in out[3]] == ["Текст про дельта.", "Ще дельта."]


def test_keeps_unique_edge_lines_and_middle_repeats() -> None:
    pages = [
        _page(
            f"Перший {WORDS[i]}",
            f"Другий {WORDS[i]}",
            "Повтор посередині",
            f"Передостанній {WORDS[i]}",
            f"Останній {WORDS[i]}",
        )
        for i in range(10)
    ]
    assert strip_page_furniture(pages) == pages


def test_small_documents_are_left_alone() -> None:
    pages = [_page("Заголовок", "Текст.") for _ in range(3)]
    assert strip_page_furniture(pages) == pages


def test_never_empties_a_page() -> None:
    pages = [_page(f"Page {i} text") for i in range(10)]
    assert strip_page_furniture(pages) == pages
