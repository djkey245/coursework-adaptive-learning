"""Перевіряч кроку обирається за його моделлю: decision — нативний, інша — self_reported."""

from __future__ import annotations

from types import SimpleNamespace

from al.llm.base import CallMeta, Clients, ProbSource


class _Gen:
    def __init__(self) -> None:
        self.calls: list[tuple[str, object]] = []

    def generate(self, prompt, schema, *, model, meta, thinking=None):  # noqa: ANN001
        self.calls.append((model, thinking))
        return schema(probs=[0.9, 0.1])


def test_decision_model_uses_native_client() -> None:
    dec = SimpleNamespace()
    clients = Clients(gen=_Gen(), dec=dec, emb=SimpleNamespace())
    assert clients.decision_for("gemini-decision-1") is dec


def test_generative_model_reports_probabilities_with_step_thinking() -> None:
    gen = _Gen()
    clients = Clients(gen=gen, dec=SimpleNamespace(), emb=SimpleNamespace())
    res = clients.decision_for("gemini-3.5-flash-lite", "minimal").yes_no(
        "Контекст",
        ["А?", "Б?"],
        model="gemini-3.5-flash-lite",
        meta=CallMeta(step="ground", role="grounder"),
    )
    assert [r.p_yes for r in res] == [0.9, 0.1]
    assert {r.source for r in res} == {ProbSource.self_reported}
    assert gen.calls == [("gemini-3.5-flash-lite", "minimal")]
