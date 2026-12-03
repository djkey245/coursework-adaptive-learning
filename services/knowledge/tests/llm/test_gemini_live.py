"""Live-тести Gemini API (запускаються вручну з GEMINI_API_KEY: pytest -m live)."""

from __future__ import annotations

import pytest
from pydantic import BaseModel

from al.llm.base import CallMeta, ProbSource
from al.llm.gemini import GeminiRaw


class _AnswerOut(BaseModel):
    answer: str


@pytest.mark.live
def test_live_decisions_yes_no() -> None:
    raw = GeminiRaw.from_env()
    res = raw.dec.yes_no(
        "Київ — столиця України.",
        ["Чи є Київ столицею України?"],
        model="gemini-decision-1",
        meta=CallMeta(step="live", role="live_test"),
    )
    assert len(res.value) == 1
    assert res.value[0].p_yes > 0.8
    assert res.value[0].source == ProbSource.native


@pytest.mark.live
def test_live_embeddings() -> None:
    raw = GeminiRaw.from_env()
    res = raw.emb.embed(
        ["тест"],
        task="document",
        model="gemini-embedding-2",
        meta=CallMeta(step="live", role="live_test"),
        dim=1536,
    )
    assert len(res.value) == 1
    assert len(res.value[0]) == 1536


@pytest.mark.live
def test_live_generate_structured() -> None:
    raw = GeminiRaw.from_env()
    res = raw.gen.generate(
        "Назви столицю України одним словом.",
        _AnswerOut,
        model="gemini-3.5-flash-lite",
        meta=CallMeta(step="live", role="live_test"),
        thinking="minimal",
    )
    assert "київ" in res.value.answer.lower()
