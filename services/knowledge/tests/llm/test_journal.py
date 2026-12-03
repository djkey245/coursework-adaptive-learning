"""Тести журналу викликів і кешу за хешем входу."""

from __future__ import annotations

import pytest
from pydantic import BaseModel
from sqlalchemy import Engine, select

from al.config import Price
from al.db.models import LlmCall
from al.db.session import make_session_factory
from al.llm.base import CallMeta, LlmError, RawClients, RawResult, TooManyOptions, YesNo
from al.llm.fakes import FakeDecision, FakeEmbedding, FakeGenerative
from al.llm.journal import journaled


class _DummyOut(BaseModel):
    answer: str


def _prices() -> dict[str, Price]:
    return {
        "gemini-3.5-flash-lite": Price(input=0.30, output=2.50),
        "gemini-decision-1": Price(input=0.10, output=0.0),
        "gemini-embedding-2": Price(input=0.20, output=0.0),
    }


def test_call_journaled(clean_db: Engine) -> None:
    factory = make_session_factory(clean_db)
    raw = RawClients(
        gen=FakeGenerative(),
        dec=FakeDecision(lambda _c, _q: 0.9),
        emb=FakeEmbedding(),
    )
    clients = journaled(raw, factory, run_id=None, prices=_prices(), cache=True)
    res = clients.dec.yes_no(
        "Контекст для перевірки",
        ["Питання?"],
        model="gemini-decision-1",
        meta=CallMeta(step="edges", role="verifier", prompt="edge_verify@v1"),
    )
    assert len(res) == 1
    assert res[0].p_yes == pytest.approx(0.9)

    with factory() as s:
        rows = s.execute(select(LlmCall)).scalars().all()
        assert len(rows) == 1
        row = rows[0]
        assert row.kind == "decision"
        assert row.cached is False
        assert row.cost_usd == pytest.approx(row.input_tokens / 1_000_000 * 0.10)


def test_cache_hit(clean_db: Engine) -> None:
    factory = make_session_factory(clean_db)
    dec = FakeDecision(lambda _c, _q: 0.8)
    raw = RawClients(gen=FakeGenerative(), dec=dec, emb=FakeEmbedding())
    clients = journaled(raw, factory, run_id=None, prices=_prices(), cache=True)
    meta = CallMeta(step="edges", role="verifier", prompt="edge_verify@v1")

    r1 = clients.dec.yes_no("ctx", ["q1"], model="gemini-decision-1", meta=meta)
    r2 = clients.dec.yes_no("ctx", ["q1"], model="gemini-decision-1", meta=meta)
    assert r1 == r2
    assert len(dec.calls) == 1

    with factory() as s:
        rows = s.execute(select(LlmCall).order_by(LlmCall.created_at)).scalars().all()
        assert len(rows) == 2
        assert rows[0].cached is False
        assert rows[1].cached is True
        assert rows[1].cost_usd == 0.0


def test_cache_disabled(clean_db: Engine) -> None:
    factory = make_session_factory(clean_db)
    dec = FakeDecision(lambda _c, _q: 0.7)
    raw = RawClients(gen=FakeGenerative(), dec=dec, emb=FakeEmbedding())
    clients = journaled(raw, factory, run_id=None, prices=_prices(), cache=False)
    meta = CallMeta(step="edges", role="verifier")

    clients.dec.yes_no("ctx", ["q1"], model="gemini-decision-1", meta=meta)
    clients.dec.yes_no("ctx", ["q1"], model="gemini-decision-1", meta=meta)
    assert len(dec.calls) == 2


class _FailingDecision(FakeDecision):
    def yes_no(
        self, context: str, questions: list[str], *, model: str, meta: CallMeta
    ) -> RawResult[list[YesNo]]:
        raise LlmError("API тимчасово недоступне")


def test_error_journaled_and_not_cached(clean_db: Engine) -> None:
    factory = make_session_factory(clean_db)
    raw = RawClients(gen=FakeGenerative(), dec=_FailingDecision(), emb=FakeEmbedding())
    clients = journaled(raw, factory, run_id=None, prices=_prices(), cache=True)
    meta = CallMeta(step="edges", role="verifier")

    with pytest.raises(LlmError):
        clients.dec.yes_no("ctx", ["q1"], model="gemini-decision-1", meta=meta)

    # Наступний виклик з робочим клієнтом не має брати кеш від помилки
    raw_ok = RawClients(
        gen=FakeGenerative(),
        dec=FakeDecision(lambda _c, _q: 0.85),
        emb=FakeEmbedding(),
    )
    clients_ok = journaled(raw_ok, factory, run_id=None, prices=_prices(), cache=True)
    res = clients_ok.dec.yes_no("ctx", ["q1"], model="gemini-decision-1", meta=meta)
    assert res[0].p_yes == pytest.approx(0.85)

    with factory() as s:
        rows = s.execute(select(LlmCall).order_by(LlmCall.created_at)).scalars().all()
        assert len(rows) == 2
        assert rows[0].error is not None
        assert rows[1].error is None
        assert rows[1].cached is False


def test_choice_limit(clean_db: Engine) -> None:
    factory = make_session_factory(clean_db)
    dec = FakeDecision()
    raw = RawClients(gen=FakeGenerative(), dec=dec, emb=FakeEmbedding())
    clients = journaled(raw, factory, run_id=None, prices=_prices(), cache=True)

    with pytest.raises(TooManyOptions):
        clients.dec.choice(
            "ctx",
            "Яка сфера?",
            [f"opt-{i}" for i in range(256)],
            model="gemini-decision-1",
            meta=CallMeta(step="bind", role="binder"),
            allow_none=False,
        )
    assert len(dec.calls) == 0


def test_batch_generate_and_embed_partial_cache_and_billing(clean_db: Engine) -> None:
    from al.config import Price

    factory = make_session_factory(clean_db)
    prices = {
        "gemini-3.1-flash-lite": Price(
            input=0.25, output=1.50, batch_input=0.125, batch_output=0.75
        ),
        "gemini-decision-1": Price(input=0.10, output=0.0),
        "gemini-embedding-2": Price(input=0.20, output=0.0, batch_input=0.10, batch_output=0.0),
    }
    gen = FakeGenerative({"extract": lambda p: _DummyOut(answer=f"res:{p}")})
    emb = FakeEmbedding()
    raw = RawClients(gen=gen, dec=FakeDecision(), emb=emb)
    clients = journaled(raw, factory, run_id=None, prices=prices, cache=True)
    meta = CallMeta(step="extract", role="extract", prompt="extract@v2")

    # Перший запит кладеться в кеш
    r1 = clients.gen.generate_batch(
        ["p1", "p2"], _DummyOut, model="gemini-3.1-flash-lite", meta=meta
    )
    assert [x.answer for x in r1] == ["res:p1", "res:p2"]

    # Повторний батч з p1, p2 (з кешу) та p3 (новий) -> у raw летить лише ["p3"]
    gen.calls.clear()
    r2 = clients.gen.generate_batch(
        ["p1", "p3", "p2"], _DummyOut, model="gemini-3.1-flash-lite", meta=meta
    )
    assert [x.answer for x in r2] == ["res:p1", "res:p3", "res:p2"]
    assert [c[2] for c in gen.calls] == ["p3"]

    # Ембединг батчем: перше звернення повної вартості batch (0.10 / 1M)
    emb_meta = CallMeta(step="chunk_index", role="embedder")
    vecs = clients.emb.embed_batch(
        ["txt-1", "txt-2"], task="document", model="gemini-embedding-2", meta=emb_meta
    )
    assert len(vecs) == 2

    with factory() as s:
        rows = s.execute(select(LlmCall)).scalars().all()
        gen_misses = [row for row in rows if row.kind == "generate" and not row.cached]
        assert len(gen_misses) == 3
        for row in gen_misses:
            expected = row.input_tokens / 1_000_000 * 0.125 + row.output_tokens / 1_000_000 * 0.75
            assert row.cost_usd == pytest.approx(expected)
        emb_rows = [row for row in rows if row.kind == "embed" and not row.cached]
        assert len(emb_rows) == 2
        for row in emb_rows:
            assert row.cost_usd == pytest.approx(row.input_tokens / 1_000_000 * 0.10)


def test_embed_batch_splits_by_max_batch_chars(
    clean_db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from al.config import Price

    monkeypatch.setattr("al.llm.journal._MAX_EMBED_BATCH_CHARS", 10)
    factory = make_session_factory(clean_db)
    prices = {
        "gemini-embedding-2": Price(input=0.20, output=0.0, batch_input=0.10, batch_output=0.0)
    }
    emb_calls: list[list[str]] = []

    class _TrackingEmb(FakeEmbedding):
        def embed_batch(self, texts, *, task, model, meta, dim=1536, job_name=None, wait=True):
            emb_calls.append(list(texts))
            return super().embed_batch(
                texts, task=task, model=model, meta=meta, dim=dim, job_name=job_name, wait=wait
            )

    raw = RawClients(gen=FakeGenerative(), dec=FakeDecision(), emb=_TrackingEmb())
    clients = journaled(raw, factory, run_id=None, prices=prices, cache=True)
    vecs = clients.emb.embed_batch(
        ["aaaaaa", "bbbbbb", "cccccc"],
        task="document",
        model="gemini-embedding-2",
        meta=CallMeta(step="chunk_index", role="embedder"),
    )
    assert emb_calls == [["aaaaaa"], ["bbbbbb"], ["cccccc"]]
    assert len(vecs) == 3
    with factory() as s:
        rows = s.execute(select(LlmCall).where(LlmCall.kind == "embed")).scalars().all()
        assert len(rows) == 3


def test_dry_run_rows_do_not_feed_real_cache(clean_db: Engine) -> None:
    """Фейкові відповіді dry-run не мають підмінювати пізніші справжні виклики."""
    factory = make_session_factory(clean_db)
    meta = CallMeta(step="profile_detect", role="detector", prompt="profile_detect@v1")

    fake_dec = FakeDecision(lambda _c, _q: 0.5)
    fake = journaled(
        RawClients(gen=FakeGenerative(), dec=fake_dec, emb=FakeEmbedding()),
        factory,
        run_id=None,
        prices=_prices(),
        cache=True,
        cache_namespace="dry-run",
    )
    fake.dec.yes_no("ctx", ["q"], model="gemini-decision-1", meta=meta)

    real_dec = FakeDecision(lambda _c, _q: 0.96)
    real = journaled(
        RawClients(gen=FakeGenerative(), dec=real_dec, emb=FakeEmbedding()),
        factory,
        run_id=None,
        prices=_prices(),
        cache=True,
    )
    res = real.dec.yes_no("ctx", ["q"], model="gemini-decision-1", meta=meta)
    assert res[0].p_yes == pytest.approx(0.96)
    assert len(real_dec.calls) == 1

    # dry-run і далі кешує сам себе, а справжній кеш не читає.
    again = fake.dec.yes_no("ctx", ["q"], model="gemini-decision-1", meta=meta)
    assert again[0].p_yes == pytest.approx(0.5)
    assert len(fake_dec.calls) == 1

    with factory() as s:
        models = sorted(r.model for r in s.execute(select(LlmCall)).scalars())
    assert models == ["dry-run:gemini-decision-1", "dry-run:gemini-decision-1", "gemini-decision-1"]


def test_make_clients_dry_run_uses_namespace(clean_db: Engine) -> None:
    from al.config import load_config
    from al.pipeline import make_clients

    cfg = load_config()
    meta = CallMeta(step="profile_detect", role="detector", prompt="profile_detect@v1")
    make_clients(clean_db, None, cfg, dry_run=True).dec.yes_no(
        "ctx", ["q"], model="gemini-decision-1", meta=meta
    )
    with make_session_factory(clean_db)() as s:
        assert [r.model for r in s.execute(select(LlmCall)).scalars()] == [
            "dry-run:gemini-decision-1"
        ]


def test_dry_run_rows_cost_nothing(clean_db: Engine) -> None:
    """Фейкові виклики (простір імен dry-run) у журналі коштують 0, хоч токени рахуються."""
    factory = make_session_factory(clean_db)
    raw = RawClients(
        gen=FakeGenerative(), dec=FakeDecision(lambda _c, _q: 0.9), emb=FakeEmbedding()
    )
    clients = journaled(
        raw, factory, run_id=None, prices=_prices(), cache=True, cache_namespace="dry-run"
    )
    clients.dec.yes_no(
        "Контекст",
        ["Питання?"],
        model="gemini-decision-1",
        meta=CallMeta(step="edges", role="verifier", prompt="edge_verify@v1"),
    )
    with factory() as s:
        row = s.execute(select(LlmCall)).scalars().one()
    assert row.model == "dry-run:gemini-decision-1"
    assert row.input_tokens > 0
    assert row.cost_usd == 0.0


def test_batch_resume_does_not_duplicate_cache_rows(clean_db: Engine) -> None:
    """Повтор batch-кроку воркером (кеш-хіти готової фази) не дублює рядки журналу."""
    from al.config import load_config
    from al.db.models import Book
    from al.db.session import session_scope
    from al.pipeline import create_run

    with session_scope(clean_db) as s:
        book = Book(title="К", source_path="/tmp/k.pdf", source_sha256="sha-resume", format="pdf")
        s.add(book)
        s.flush()
        run_id = create_run(s, book, load_config()).id
        other_id = create_run(s, book, load_config()).id

    factory = make_session_factory(clean_db)
    gen = FakeGenerative({"extract": lambda p: _DummyOut(answer=p)})
    raw = RawClients(gen=gen, dec=FakeDecision(), emb=FakeEmbedding())
    meta = CallMeta(step="extract", role="extract", prompt="extract@v8")
    model = "gemini-3.1-flash-lite"

    clients = journaled(raw, factory, run_id=run_id, prices=_prices(), cache=True)
    for _ in range(3):  # перший прохід і два опитування батчу
        clients.gen.generate_batch(["p1", "p2"], _DummyOut, model=model, meta=meta)
    # Інший запуск тієї ж книги — справжній кеш-хіт, його журналюємо.
    other = journaled(raw, factory, run_id=other_id, prices=_prices(), cache=True)
    other.gen.generate_batch(["p1", "p2"], _DummyOut, model=model, meta=meta)

    with factory() as s:
        rows = s.execute(select(LlmCall.run_id, LlmCall.cached)).all()
    assert sorted((r == run_id, c) for r, c in rows) == [
        (False, True),
        (False, True),
        (True, False),
        (True, False),
    ]
