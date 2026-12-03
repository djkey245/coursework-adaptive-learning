"""Тести детермінованих фейків."""

from __future__ import annotations

import math

from pydantic import BaseModel

from al.llm.base import CallMeta
from al.llm.fakes import FakeEmbedding, FakeGenerative


class _Out(BaseModel):
    ok: bool


def test_fake_embedding_deterministic() -> None:
    emb = FakeEmbedding()
    meta = CallMeta(step="chunk_index", role="embedder")
    v1 = emb.embed(["Хмельниччина 1648"], task="document", model="gemini-embedding-2", meta=meta)
    v2 = emb.embed(["Хмельниччина 1648"], task="document", model="gemini-embedding-2", meta=meta)
    v3 = emb.embed(["Інший текст"], task="document", model="gemini-embedding-2", meta=meta)

    assert len(v1.value[0]) == 1536
    assert v1.value[0] == v2.value[0]
    assert v1.value[0] != v3.value[0]
    norm = math.sqrt(sum(x * x for x in v1.value[0]))
    assert abs(norm - 1.0) < 1e-6


def test_fake_generative() -> None:
    gen = FakeGenerative({"extractor": lambda _p: _Out(ok=True)})
    res = gen.generate(
        "prompt",
        _Out,
        model="gemini-3.5-flash-lite",
        meta=CallMeta(step="extract", role="extractor"),
    )
    assert res.value.ok is True
    assert res.usage.input_tokens >= 1


def test_fake_generative_has_default_tree_structure() -> None:
    """У dry-run крок tree не падає: без заголовків-кандидатів дерево лишається плоским."""
    from al.llm.base import CallMeta
    from al.llm.fakes import FakeGenerative
    from al.tree_llm import TreeStructureOut

    res = FakeGenerative().generate(
        "p",
        TreeStructureOut,
        model="dry-run:gen",
        meta=CallMeta(step="tree", role="tree_structurer", prompt="tree_structure@v1"),
    )
    assert res.value.headings == []


def test_explicit_handler_overrides_default() -> None:
    """Власний обробник ролі сильніший за типову відповідь за схемою."""
    from al.llm.base import CallMeta
    from al.llm.fakes import FakeGenerative
    from al.tree_llm import HeadingOut, TreeStructureOut

    custom = TreeStructureOut(headings=[HeadingOut(ids=[1], level=1)])
    res = FakeGenerative({"tree_structurer": lambda _p: custom}).generate(
        "p",
        TreeStructureOut,
        model="m",
        meta=CallMeta(step="tree", role="tree_structurer", prompt="x"),
    )
    assert res.value == custom
