"""Тести автовизначення профілю книги."""

from __future__ import annotations

from al.config import load_config
from al.ingest.model import PageText, RawDocument, TocEntry
from al.llm.base import CallMeta, YesNo
from al.llm.fakes import FakeDecision
from al.profile import (
    PROFILE_MODEL,
    PROFILE_PROMPT,
    PROFILES,
    QUESTION,
    detect_profile,
    profile_context,
)
from al.prompts.registry import resolve_prompt_path


class _Dec:
    """Адаптер сирого FakeDecision до DecisionClient."""

    def __init__(self, p: float) -> None:
        self.raw = FakeDecision(lambda _c, _q: p)
        self.metas: list[CallMeta] = []

    def yes_no(
        self, context: str, questions: list[str], *, model: str, meta: CallMeta
    ) -> list[YesNo]:
        self.metas.append(meta)
        return self.raw.yes_no(context, questions, model=model, meta=meta).value


def _doc(words: int = 5000) -> RawDocument:
    text = " ".join(f"слово{i}" for i in range(words))
    return RawDocument(
        format="pdf",
        title="Історія України",
        pages=[PageText(page_no=1, text=text, lines=[])],
        toc=[TocEntry(level=1, title="Київська Русь", page_no=1)],
        language="uk",
    )


def test_detect_humanities_above_threshold() -> None:
    dec = _Dec(0.8)
    choice = detect_profile(_doc(), dec, model=PROFILE_MODEL, prompt_ref=PROFILE_PROMPT)
    assert choice.value == "humanities"
    assert choice.source == "auto"
    assert choice.p_humanities == 0.8
    assert len(dec.raw.calls) == 1
    assert dec.metas[0].step == "profile_detect"
    assert dec.metas[0].role == "profile_detector"
    assert dec.metas[0].prompt == PROFILE_PROMPT


def test_detect_default_below_threshold() -> None:
    choice = detect_profile(_doc(), _Dec(0.3), model=PROFILE_MODEL, prompt_ref=PROFILE_PROMPT)
    assert choice.value == "default"
    assert choice.source == "auto"
    assert choice.p_humanities == 0.3


def test_question_text_is_fixed() -> None:
    assert QUESTION.startswith("Чи це наративна гуманітарна книга")


def test_context_contains_title_toc_and_text_limited() -> None:
    ctx = profile_context(_doc(), max_words=100)
    assert "Історія України" in ctx
    assert "Київська Русь" in ctx
    assert "слово99" in ctx
    assert "слово100" not in ctx


def test_context_without_toc_uses_heading_like_lines() -> None:
    doc = _doc(10)
    doc.toc = []
    long_line = "довгий звичайний рядок тексту, який точно не заголовок, бо є крапка."
    doc.pages[0].text = f"Розділ 1. Початок\n{long_line}"
    ctx = profile_context(doc)
    assert "Розділ 1. Початок" in ctx


def test_profiles_point_to_existing_configs() -> None:
    assert set(PROFILES) == {"default", "humanities"}
    for path in PROFILES.values():
        assert path.is_file()
        load_config(path)


def test_prompt_file_exists() -> None:
    resolve_prompt_path(PROFILE_PROMPT)
