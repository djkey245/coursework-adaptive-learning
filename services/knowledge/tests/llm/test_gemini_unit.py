"""Unit-тести Gemini-клієнтів (без мережі, з підміненим SDK) і fallback."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from al.llm.base import CallMeta, ContextTooLarge, ProbSource
from al.llm.fakes import FakeGenerative
from al.llm.fallback import SelfReportedDecision, _YesNoBatchOut
from al.llm.gemini import GeminiDecision, GeminiEmbedding, GeminiGenerative


class _FakeDecisionsEndpoint:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def create(
        self, *, model: str, input: str, questions: dict, timeout: float | None = None
    ) -> SimpleNamespace:
        self.calls.append(
            {"model": model, "input": input, "questions": questions, "timeout": timeout}
        )
        answers = {}
        for key, q in questions.items():
            if q["type"] == "noul":
                # кодуємо індекс питання у дробову частину для перевірки порядку
                p = 0.5 + (int(q["instructions"].split("#")[1]) % 40) * 0.01
                answers[key] = SimpleNamespace(type="noul", noul=p, confidence=p)
            elif q["type"] == "choice":
                probs = {k: 0.05 for k in q["criteria"]}
                probs["z_none"] = 0.85
                answers[key] = SimpleNamespace(
                    type="choice",
                    choice="z_none",
                    probabilities=probs,
                    confidence=0.85,
                )
            elif q["type"] == "score":
                level = int(q["instructions"].split("#")[1]) % len(q["criteria"])
                answers[key] = SimpleNamespace(type="score", score=level, confidence=0.9)
        return SimpleNamespace(
            answers=answers,
            usage=SimpleNamespace(total_input_tokens=120, total_output_tokens=0),
        )


def test_only_gemini_module_imports_google_genai() -> None:
    src_root = Path(__file__).resolve().parents[2] / "src" / "al"
    offenders: list[str] = []
    for py_file in src_root.rglob("*.py"):
        if py_file.name == "gemini.py":
            continue
        text = py_file.read_text(encoding="utf-8")
        if "google.genai" in text or "from google import genai" in text:
            offenders.append(str(py_file))
    assert offenders == []


def test_yes_no_batches_2500_questions() -> None:
    endpoint = _FakeDecisionsEndpoint()
    fake_sdk = SimpleNamespace(decisions=endpoint)
    dec = GeminiDecision(fake_sdk)

    questions = [f"Питання #{i}" for i in range(2500)]
    res = dec.yes_no(
        "Спільний контекст",
        questions,
        model="gemini-decision-1",
        meta=CallMeta(step="edges", role="verifier"),
    )
    assert [len(c["questions"]) for c in endpoint.calls] == [1000, 1000, 500]
    assert len(res.value) == 2500
    assert res.value[0].source == ProbSource.native
    assert res.value[42].p_yes == pytest.approx(0.5 + (42 % 40) * 0.01)
    assert res.value[2499].p_yes == pytest.approx(0.5 + (2499 % 40) * 0.01)


def test_choice_allow_none_last_and_maps_to_none() -> None:
    endpoint = _FakeDecisionsEndpoint()
    fake_sdk = SimpleNamespace(decisions=endpoint)
    dec = GeminiDecision(fake_sdk)

    res = dec.choice(
        "Текст чанка",
        "До якої сфери?",
        ["Хмельниччина", "Руїна"],
        model="gemini-decision-1",
        meta=CallMeta(step="bind", role="binder"),
        allow_none=True,
    )
    criteria = endpoint.calls[0]["questions"]["q_0"]["criteria"]
    assert list(criteria.keys())[-1] == "z_none"
    assert criteria["z_none"] == "Жоден із наведених"
    assert res.value.index is None
    assert len(res.value.probs) == 2


def test_context_too_large_raises_without_call() -> None:
    endpoint = _FakeDecisionsEndpoint()
    fake_sdk = SimpleNamespace(decisions=endpoint)
    dec = GeminiDecision(fake_sdk)

    huge_context = "а" * (256_001 * 4)
    with pytest.raises(ContextTooLarge):
        dec.yes_no(
            huge_context,
            ["Питання?"],
            model="gemini-decision-1",
            meta=CallMeta(step="edges", role="verifier"),
        )
    assert endpoint.calls == []


def test_gemini_generative_and_embedding_unit() -> None:
    class _Schema(BaseModel):
        answer: str

    calls: list[dict] = []

    class _FakeModels:
        def generate_content(self, *, model: str, contents: str, config: object) -> SimpleNamespace:
            calls.append({"fn": "gen", "model": model, "contents": contents})
            return SimpleNamespace(
                text='{"answer": "Київ"}',
                usage_metadata=SimpleNamespace(
                    prompt_token_count=10, candidates_token_count=4, thoughts_token_count=2
                ),
            )

        def embed_content(self, *, model: str, contents: object, config: object) -> SimpleNamespace:
            calls.append({"fn": "emb", "model": model, "contents": contents})
            count = len(contents) if isinstance(contents, list) else 1
            return SimpleNamespace(
                embeddings=[SimpleNamespace(values=[0.1] * 1536) for _ in range(count)]
            )

    sdk = SimpleNamespace(models=_FakeModels())
    gen = GeminiGenerative(sdk)
    g_res = gen.generate(
        "Столиця?",
        _Schema,
        model="gemini-3.5-flash-lite",
        meta=CallMeta(step="test", role="tester"),
        thinking="minimal",
    )
    assert g_res.value.answer == "Київ"
    assert g_res.usage.input_tokens == 10
    assert g_res.usage.output_tokens == 6

    emb = GeminiEmbedding(sdk)
    e_res = emb.embed(
        ["а", "б"],
        task="document",
        model="gemini-embedding-2",
        meta=CallMeta(step="chunk_index", role="embedder"),
    )
    assert len(e_res.value) == 2
    assert len(e_res.value[0]) == 1536
    emb_calls = [c for c in calls if c["fn"] == "emb"]
    assert len(emb_calls) == 1
    assert isinstance(emb_calls[0]["contents"], list)
    assert len(emb_calls[0]["contents"]) == 2


def test_self_reported_decision() -> None:
    fake_gen = FakeGenerative({"verifier": lambda _p: _YesNoBatchOut(probs=[0.88, 0.12])})

    # Прямий виклик через обгортку без БД не потрібен: тестуємо через протокол GenerativeClient
    class _DirectGen:
        def generate(self, prompt, schema, *, model, meta, thinking=None):
            return fake_gen.generate(prompt, schema, model=model, meta=meta).value

    dec = SelfReportedDecision(_DirectGen())
    ans = dec.yes_no(
        "Контекст",
        ["q1", "q2"],
        model="gemini-3.5-flash-lite",
        meta=CallMeta(step="eval", role="verifier"),
    )
    assert [a.p_yes for a in ans] == pytest.approx([0.88, 0.12])
    assert all(a.source == ProbSource.self_reported for a in ans)


def test_gemini_batch_generate_and_embed_and_pending() -> None:
    from al.llm.base import BatchPendingError

    class _Schema(BaseModel):
        answer: str

    class _FakeBatches:
        def __init__(self) -> None:
            self.created: list[dict] = []
            self.created_emb: list[dict] = []
            self.get_calls: list[str] = []
            self.polls_until_done: dict[str, int] = {}

        def create(self, *, model: str, src: object, config: dict) -> SimpleNamespace:
            self.created.append({"model": model, "src": src, "config": config})
            name = f"batches/gen-{len(self.created)}"
            self.polls_until_done[name] = 1
            return SimpleNamespace(
                name=name,
                state=SimpleNamespace(name="JOB_STATE_PENDING"),
                done=False,
                dest=None,
                error=None,
            )

        def create_embeddings(self, *, model: str, src: dict, config: dict) -> SimpleNamespace:
            self.created_emb.append({"model": model, "src": src, "config": config})
            name = f"batches/emb-{len(self.created_emb)}"
            return SimpleNamespace(
                name=name,
                state=SimpleNamespace(name="JOB_STATE_SUCCEEDED"),
                done=True,
                error=None,
                dest=SimpleNamespace(
                    inlined_embed_content_responses=[
                        SimpleNamespace(
                            response=SimpleNamespace(
                                embedding=SimpleNamespace(values=[0.25] * 1536)
                            ),
                            error=None,
                        )
                        for _ in src["inlined_requests"].contents
                    ]
                ),
            )

        def get(self, *, name: str) -> SimpleNamespace:
            self.get_calls.append(name)
            rem = self.polls_until_done.get(name, 0)
            if rem > 0:
                self.polls_until_done[name] = rem - 1
                return SimpleNamespace(
                    name=name,
                    state=SimpleNamespace(name="JOB_STATE_RUNNING"),
                    done=False,
                    dest=None,
                    error=None,
                )
            return SimpleNamespace(
                name=name,
                state=SimpleNamespace(name="JOB_STATE_SUCCEEDED"),
                done=True,
                error=None,
                dest=SimpleNamespace(
                    inlined_responses=[
                        SimpleNamespace(
                            error=None,
                            response=SimpleNamespace(
                                text='{"answer": "A1"}',
                                usage_metadata=SimpleNamespace(
                                    prompt_token_count=10,
                                    candidates_token_count=5,
                                    thoughts_token_count=0,
                                ),
                            ),
                        ),
                        SimpleNamespace(
                            error=None,
                            response=SimpleNamespace(
                                text='{"answer": "A2"}',
                                usage_metadata=SimpleNamespace(
                                    prompt_token_count=12,
                                    candidates_token_count=6,
                                    thoughts_token_count=1,
                                ),
                            ),
                        ),
                    ]
                ),
            )

    batches = _FakeBatches()
    sdk = SimpleNamespace(batches=batches)
    gen = GeminiGenerative(sdk, poll_interval_s=0.0)

    # wait=False одразу кидає BatchPendingError з іменем задачі
    with pytest.raises(BatchPendingError) as exc_info:
        gen.generate_batch(
            ["q1", "q2"],
            _Schema,
            model="gemini-3.1-flash-lite",
            meta=CallMeta(step="extract", role="extractor"),
            wait=False,
        )
    job_name = exc_info.value.job_name
    assert job_name == "batches/gen-1"
    assert len(batches.created) == 1

    # Повторний виклик із job_name дочікується результату без повторного batches.create
    res = gen.generate_batch(
        ["q1", "q2"],
        _Schema,
        model="gemini-3.1-flash-lite",
        meta=CallMeta(step="extract", role="extractor"),
        job_name=job_name,
        wait=True,
    )
    assert len(batches.created) == 1
    assert len(batches.get_calls) >= 2
    assert [r.value.answer for r in res] == ["A1", "A2"]
    assert res[1].usage.output_tokens == 7

    emb = GeminiEmbedding(sdk, poll_interval_s=0.0)
    e_res = emb.embed_batch(
        ["t1", "t2", "t3"],
        task="document",
        model="gemini-embedding-2",
        meta=CallMeta(step="chunk_index", role="embedder"),
        dim=1536,
    )
    assert len(batches.created_emb) == 1
    assert [len(r.value) for r in e_res] == [1536, 1536, 1536]


class ReadTimeout(Exception):
    """Імітує httpx.ReadTimeout (перевірка повтору йде за назвою класу)."""


class _BadRequest(Exception):
    status_code = 400


def _flaky(endpoint: _FakeDecisionsEndpoint, failures: list[Exception]) -> SimpleNamespace:
    def create(**kwargs):
        if failures:
            raise failures.pop(0)
        return endpoint.create(**kwargs)

    return SimpleNamespace(decisions=SimpleNamespace(create=create))


def test_decision_retries_timeout_and_passes_timeout() -> None:
    endpoint = _FakeDecisionsEndpoint()
    dec = GeminiDecision(_flaky(endpoint, [ReadTimeout(), ReadTimeout()]), attempts=3, backoff_s=0)
    res = dec.yes_no(
        "Контекст", ["Питання #1"], model="gemini-decision-1", meta=CallMeta(step="t", role="t")
    )
    assert len(res.value) == 1
    assert len(endpoint.calls) == 1


def test_decision_deadline_retries_hung_call() -> None:
    import threading
    import time

    endpoint = _FakeDecisionsEndpoint()
    release = threading.Event()
    calls = {"n": 0}

    def create(**kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            release.wait(5)  # перший запит «висить» довше дедлайну
        return endpoint.create(**kwargs)

    dec = GeminiDecision(
        SimpleNamespace(decisions=SimpleNamespace(create=create)), timeout_s=0.1, backoff_s=0
    )
    t0 = time.time()
    res = dec.yes_no("К", ["Питання #1"], model="m", meta=CallMeta(step="t", role="t"))
    release.set()
    assert len(res.value) == 1
    assert calls["n"] == 2
    assert time.time() - t0 < 1.0


def test_decision_gives_up_after_attempts_and_skips_non_retriable() -> None:
    from al.llm.base import LlmError

    endpoint = _FakeDecisionsEndpoint()
    dec = GeminiDecision(_flaky(endpoint, [ReadTimeout()] * 3), backoff_s=0, attempts=3)
    with pytest.raises(LlmError):
        dec.yes_no("К", ["Питання #1"], model="m", meta=CallMeta(step="t", role="t"))

    failures: list[Exception] = [_BadRequest(), ReadTimeout()]
    dec = GeminiDecision(_flaky(endpoint, failures), backoff_s=0)
    with pytest.raises(LlmError):
        dec.yes_no("К", ["Питання #1"], model="m", meta=CallMeta(step="t", role="t"))
    assert len(failures) == 1  # 400 не повторюється


def test_decision_limits_inflight_requests() -> None:
    import threading
    import time

    from al.parallel import pmap

    lock = threading.Lock()
    state = {"now": 0, "peak": 0}
    endpoint = _FakeDecisionsEndpoint()

    def create(**kwargs):
        with lock:
            state["now"] += 1
            state["peak"] = max(state["peak"], state["now"])
        time.sleep(0.02)
        with lock:
            state["now"] -= 1
        return endpoint.create(**kwargs)

    dec = GeminiDecision(SimpleNamespace(decisions=SimpleNamespace(create=create)), max_inflight=3)
    pmap(
        lambda i: dec.yes_no("К", [f"Питання #{i}"], model="m", meta=CallMeta(step="t", role="t")),
        list(range(12)),
        12,
    )
    assert state["peak"] == 3


def test_decision_hedge_returns_duplicate_answer_without_waiting_deadline() -> None:
    import threading
    import time

    endpoint = _FakeDecisionsEndpoint()
    release = threading.Event()
    calls = {"n": 0}
    lock = threading.Lock()

    def create(**kwargs):
        with lock:
            calls["n"] += 1
            n = calls["n"]
        if n == 1:
            release.wait(5)  # перший запит «завис»
        return endpoint.create(**kwargs)

    dec = GeminiDecision(
        SimpleNamespace(decisions=SimpleNamespace(create=create)),
        hedge_s=0.05,
        timeout_s=3.0,
        backoff_s=0,
    )
    t0 = time.time()
    res = dec.yes_no("К", ["Питання #1"], model="m", meta=CallMeta(step="t", role="t"))
    elapsed = time.time() - t0
    release.set()
    assert len(res.value) == 1
    assert calls["n"] == 2
    assert elapsed < 1.0  # дубль відповів, дедлайн 3 с не чекали


def test_decision_hedge_not_sent_for_fast_answer() -> None:
    endpoint = _FakeDecisionsEndpoint()
    dec = GeminiDecision(SimpleNamespace(decisions=endpoint), hedge_s=0.5)
    dec.yes_no("К", ["Питання #1"], model="m", meta=CallMeta(step="t", role="t"))
    assert len(endpoint.calls) == 1


def test_embed_tokens_reads_vertex_statistics() -> None:
    from al.llm.gemini import _embed_tokens

    dev = SimpleNamespace(usage_metadata=SimpleNamespace(prompt_token_count=42), embeddings=[])
    vertex = SimpleNamespace(
        usage_metadata=None,
        embeddings=[
            SimpleNamespace(statistics=SimpleNamespace(token_count=7)),
            SimpleNamespace(statistics=SimpleNamespace(token_count=5)),
        ],
    )
    assert _embed_tokens(dev) == 42
    assert _embed_tokens(vertex) == 12


def test_thinking_level_maps_to_budget_for_2_5() -> None:
    from al.llm.gemini import _build_thinking_config

    cfg_25 = _build_thinking_config("minimal", "gemini-2.5-flash-lite")
    assert cfg_25 is not None and cfg_25.thinking_budget == 0 and cfg_25.thinking_level is None
    cfg_31 = _build_thinking_config("minimal", "gemini-3.1-flash-lite")
    assert cfg_31 is not None and cfg_31.thinking_level is not None
