"""Логіка пакета питань тесту рівня: кандидати, цитати, повтор, історія."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from pydantic import BaseModel
from sqlalchemy.orm import Session

from al.config import load_config
from al.db.models import DocNode, Page
from al.llm.fakes import FakeGenerative
from al.quiz.batch import (
    HistoryItem,
    QuizGenerateOut,
    QuizItemOut,
    QuizSectionsOut,
    QuizUnavailable,
    _contains,
    make_batch,
)
from al.quiz.resolve import normalize_history
from al.quiz.sources import Section, load_sections, toc_anchor

from .test_sources import _book_run, _make_pdf

LONG = "Масиви зберігають елементи послідовно в пам'яті комп'ютера. " * 12
CANDIDATE = re.compile(r"^\d+\. (\S+) \| ", re.M)
FRAGMENT = re.compile(r"=== фрагмент (\S+) \| [^\n]*===\n(.*?)\n=== кінець фрагмента ===", re.S)


def _sec(anchor: str, level: int, leaf: bool, text: str) -> Section:
    return Section(anchor, anchor, f"path {anchor}", level, leaf, lambda: text)


def _item(anchor: str, quote: str) -> QuizItemOut:
    return QuizItemOut(
        anchor=anchor,
        stem=f"Питання {anchor}?",
        options=["так", "ні А", "ні Б", "ні В"],
        correct_index=0,
        quote=quote,
    )


class _Gen:
    """Як журнальований клієнт: повертає значення, а не `RawResult`."""

    def __init__(self, handlers: dict) -> None:  # type: ignore[type-arg]
        self._fake = FakeGenerative(handlers)

    @property
    def calls(self) -> list[tuple[str, str, str]]:
        return self._fake.calls

    def generate(self, prompt, schema, *, model, meta, thinking=None):  # type: ignore[no-untyped-def]
        return self._fake.generate(prompt, schema, model=model, meta=meta, thinking=thinking).value


def _gen(sections_h=None, generate_h=None) -> tuple[_Gen, list[str]]:  # type: ignore[no-untyped-def]
    prompts: list[str] = []

    def pick(prompt: str) -> BaseModel:
        prompts.append(prompt)
        return QuizSectionsOut(anchors=CANDIDATE.findall(prompt))

    def write(prompt: str) -> BaseModel:
        return QuizGenerateOut(
            items=[_item(a, t.split(".")[0]) for a, t in FRAGMENT.findall(prompt)]
        )

    handlers = {
        "quiz_section_picker": sections_h or pick,
        "quiz_question_writer": generate_h or write,
    }
    return _Gen(handlers), prompts


CFG = load_config()


def test_candidates_are_leaves_and_unused() -> None:
    secs = [
        _sec("a", 1, False, LONG),
        _sec("a1", 2, True, LONG),
        _sec("a2", 2, True, LONG),
        _sec("b", 1, True, LONG),
    ]
    gen, prompts = _gen()
    make_batch(secs, "ціль", None, [HistoryItem(anchor="a1", stem="s", correct=True)], 2, gen, CFG)
    listed = CANDIDATE.findall(prompts[0])
    assert listed == ["a2", "b"]  # без батька «a» і без вже використаного «a1»
    assert "правильно" in prompts[0]


def test_short_leaf_is_replaced_by_parent() -> None:
    secs = [_sec("a", 1, False, LONG), _sec("a1", 2, True, "коротко")]
    gen, prompts = _gen()
    qs = make_batch(secs, "ціль", None, [], 1, gen, CFG)
    assert CANDIDATE.findall(prompts[0]) == ["a"]
    assert [q.anchor for q in qs] == ["a"]


def test_invalid_quote_dropped() -> None:
    secs = [_sec(x, 1, True, LONG) for x in "abcd"]

    def write(prompt: str) -> BaseModel:
        items = [_item(a, t.split(".")[0]) for a, t in FRAGMENT.findall(prompt)]
        items[1] = _item(items[1].anchor, "цього тексту немає в розділі")
        return QuizGenerateOut(items=items)

    gen, _ = _gen(generate_h=write)
    qs = make_batch(secs, "ціль", None, [], 4, gen, CFG)
    assert len(qs) == 3
    assert all(q.correct_index == 0 and len(q.options) == 4 for q in qs)
    assert len({q.id for q in qs}) == 3


def test_duplicate_or_empty_options_dropped() -> None:
    """Питання без 4 різних непорожніх варіантів відкидається, решта пакета лишається."""
    secs = [_sec(x, 1, True, LONG) for x in "abcd"]

    def write(prompt: str) -> BaseModel:
        items = [_item(a, t.split(".")[0]) for a, t in FRAGMENT.findall(prompt)]
        items[1].options = ["так", "Так ", "ні Б", "ні В"]  # дубль після нормалізації
        items[2].options = ["так", "  ", "ні Б", "ні В"]  # порожній варіант
        return QuizGenerateOut(items=items)

    gen, _ = _gen(generate_h=write)
    qs = make_batch(secs, "ціль", None, [], 4, gen, CFG)
    assert [q.anchor for q in qs] == ["a", "d"]


def test_retry_once_when_less_than_two() -> None:
    secs = [_sec(x, 1, True, LONG) for x in "abc"]
    calls = {"n": 0}

    def write(prompt: str) -> BaseModel:
        calls["n"] += 1
        found = FRAGMENT.findall(prompt)
        good = [_item(a, t.split(".")[0]) for a, t in found]
        if calls["n"] == 1:
            return QuizGenerateOut(items=good[:1])
        return QuizGenerateOut(items=good)

    gen, _ = _gen(generate_h=write)
    assert len(make_batch(secs, "ціль", None, [], 3, gen, CFG)) == 3
    assert calls["n"] == 2

    calls["n"] = 0
    gen2, _ = _gen(generate_h=lambda p: QuizGenerateOut(items=[_item("a", LONG.split(".")[0])]))
    with pytest.raises(QuizUnavailable):
        make_batch(secs, "ціль", None, [], 3, gen2, CFG)
    assert sum(1 for c in gen2.calls if c[1] == "quiz_question_writer") == 2


def test_quote_matches_pdf_text_with_broken_words() -> None:
    """У PDF слова рвуться переносом рядка («возмож ность»), модель цитує їх цілими."""
    pdf = (
        "Идея программного обеспечения состоит в том, чтобы дать простую возмож ность изменять поведение. "
        * 8
    )
    secs = [_sec(x, 1, True, pdf) for x in "ab"]

    def write(prompt: str) -> BaseModel:
        quote = "дать простую возможность изменять поведение"
        return QuizGenerateOut(items=[_item(a, quote) for a, _ in FRAGMENT.findall(prompt)])

    gen, _ = _gen(generate_h=write)
    assert [q.anchor for q in make_batch(secs, "ціль", None, [], 2, gen, CFG)] == ["a", "b"]


def test_contains_ignores_pdf_list_markers_and_punctuation() -> None:
    """Сторінка «Чистой архитектуры»: маркер списку `\x81`, нерозривні пробіли, перенос «ко\nторые»."""
    page = (
        "Цель принципов\xa0— создать программные структуры среднего уровня, ко\nторые:\n\x81\n"
        "\x81 терпимы к\xa0изменениям;\n\x81\n\x81 просты и\xa0понятны;"
    )
    quote = (
        "Цель принципов — создать программные структуры среднего уровня, которые: "
        "терпимы к изменениям; просты и понятны;"
    )
    assert _contains(page, quote)
    assert not _contains(page, "Цель принципов — создать программные структуры нижнего уровня")


def test_contains_accepts_ellipsis_parts_in_order() -> None:
    text = (
        "SRP: принцип единственной ответственности. Закон Конвея. Каждый модуль имеет одну причину."
    )
    assert _contains(
        text, "SRP: принцип единственной ответственности. ... Каждый модуль имеет одну причину."
    )
    assert _contains(text, "принцип единственной ответственности… Каждый модуль имеет одну причину")
    # Частини не в тому порядку або занадто короткі — не доказ.
    assert not _contains(
        text, "Каждый модуль имеет одну причину ... принцип единственной ответственности"
    )
    assert not _contains(text, "SRP ... Каждый модуль имеет одну причину")


def test_retry_prompt_differs_so_call_cache_misses() -> None:
    """Повтор із тим самим промптом отримав би з кешу ту саму відповідь."""
    secs = [_sec(x, 1, True, LONG) for x in "abc"]
    prompts: list[str] = []

    def write(prompt: str) -> BaseModel:
        prompts.append(prompt)
        return QuizGenerateOut(items=[])

    gen, _ = _gen(generate_h=write)
    with pytest.raises(QuizUnavailable):
        make_batch(secs, "ціль", None, [], 3, gen, CFG)
    assert len(prompts) == 2 and prompts[0] != prompts[1]
    assert "Спроба 2" in prompts[1] and "Спроба" not in prompts[0]


def test_no_candidates_unavailable() -> None:
    gen, _ = _gen()
    with pytest.raises(QuizUnavailable):
        make_batch([_sec("a", 1, True, "коротко")], "ціль", None, [], 2, gen, CFG)


def test_section_text_truncated_to_max_chars() -> None:
    cfg = load_config()
    cfg.quiz.max_section_chars = 100
    text = "слово " * 20 + "ХВІСТ " * 100
    gen, _ = _gen()
    qs = make_batch(
        [_sec("a", 1, True, text), _sec("b", 1, True, text)], "ціль", None, [], 2, gen, cfg
    )
    writer = [c for c in gen.calls if c[1] == "quiz_question_writer"][0][2]
    assert "ХВІСТ" not in writer
    assert len(qs) == 2


def test_history_toc_anchors_normalized_after_tree(db_session: Session, tmp_path: Path) -> None:
    pdf = tmp_path / "h.pdf"
    _make_pdf(pdf)
    book, run = _book_run(db_session, pdf)
    before = load_sections(db_session, run, book)
    assert before is not None
    used = toc_anchor(2, "1.1 Масиви")
    assert any(s.anchor == used for s in before)

    # Тепер дерево готове: «1.1 Масиви» — вузол із текстом.
    ids = {}
    for ordinal, (title, level, parent, ps, pe) in enumerate(
        [("К", 0, None, 1, 3), ("Розділ 1", 1, "К", 1, 2), ("1.1 Масиви", 2, "Розділ 1", 2, 2)]
        + [("Розділ 2", 1, "К", 3, 3)]
    ):
        node = DocNode(
            run_id=run.id,
            parent_id=ids.get(parent),
            level=level,
            ordinal=ordinal,
            title=title,
            page_start=ps,
            page_end=pe,
            char_start=0,
            char_end=10,
            path=title,
        )
        db_session.add(node)
        db_session.flush()
        ids[title] = node.id
    for n in (1, 2, 3):
        db_session.add(Page(run_id=run.id, page_no=n, text=LONG))
    db_session.flush()

    history = [HistoryItem(anchor=used, stem="s", correct=True)]
    normalized = normalize_history(db_session, run.id, [h.anchor for h in history])
    assert normalized == [f"node:{ids['1.1 Масиви']}"]
    history = [h.model_copy(update={"anchor": a}) for h, a in zip(history, normalized, strict=True)]

    sections = load_sections(db_session, run, book)
    assert sections is not None
    gen, prompts = _gen()
    make_batch(sections, "ціль", None, history, 4, gen, CFG)
    assert f"node:{ids['1.1 Масиви']} |" not in prompts[0]
    assert f"node:{ids['Розділ 2']} |" in prompts[0]


def test_anchor_given_as_section_path_is_accepted() -> None:
    """Модель часто повертає в `anchor` шлях розділу з заголовка фрагмента, а не якір."""
    secs = [_sec(x, 1, True, LONG) for x in "ab"]

    def write(prompt: str) -> BaseModel:
        return QuizGenerateOut(
            items=[_item(f" path {a} ", t.split(".")[0]) for a, t in FRAGMENT.findall(prompt)]
        )

    gen, _ = _gen(generate_h=write)
    qs = make_batch(secs, "ціль", None, [], 2, gen, CFG)
    assert [q.anchor for q in qs] == ["a", "b"]


def test_bare_uuid_anchor_without_node_prefix_is_accepted() -> None:
    """Модель іноді обрізає префікс `node:` в якорі й при виборі розділів, і при генерації."""
    u1 = "11111111-1111-1111-1111-111111111111"
    u2 = "22222222-2222-2222-2222-222222222222"
    u3 = "33333333-3333-3333-3333-333333333333"
    secs = [_sec(f"node:{u}", 1, True, LONG) for u in (u1, u2, u3)]

    def pick(_prompt: str) -> BaseModel:
        return QuizSectionsOut(anchors=[u3, u2])

    def write(prompt: str) -> BaseModel:
        return QuizGenerateOut(
            items=[
                _item(a.removeprefix("node:"), t.split(".")[0])
                for a, t in FRAGMENT.findall(prompt)
            ]
        )

    gen, _ = _gen(sections_h=pick, generate_h=write)
    qs = make_batch(secs, "ціль", None, [], 2, gen, CFG)
    assert [q.anchor for q in qs] == [f"node:{u3}", f"node:{u2}"]
