"""Спільний обмежувач TPM у Postgres: відро на модель, поповнення в часі, виправлення."""

from __future__ import annotations

import threading
from types import SimpleNamespace

from sqlalchemy import Engine, text

from al.llm.base import CallMeta
from al.llm.gemini import GeminiDecision, estimate_decision_tokens
from al.ratelimit import PgTokenLimiter


def _level(engine: Engine, model: str) -> float:
    with engine.connect() as c:
        return float(
            c.execute(
                text("SELECT tokens FROM knowledge.rate_buckets WHERE model = :m"), {"m": model}
            ).scalar_one()
        )


def test_acquire_takes_tokens_and_waits_when_empty(clean_db: Engine) -> None:
    sleeps: list[float] = []
    # Місткість 6000·50/60 = 5000, поповнення (6000 − 5000)/60 ≈ 17/с.
    lim = PgTokenLimiter(clean_db, {"m": 6000}, headroom=1.0, burst_s=50, sleep=sleeps.append)
    lim.acquire("m", 5000)
    assert _level(clean_db, "m") < 10  # місткість 5000 − 5000 (+ поповнення за мілісекунди)
    assert sleeps == []

    # Бракує 4000 токенів при поповненні ≈17/с: чекає частинами, поки не набереться.
    with clean_db.begin() as c:
        c.execute(text("UPDATE knowledge.rate_buckets SET tokens = 0 WHERE model = 'm'"))
    calls = {"n": 0}

    def fake_sleep(s: float) -> None:
        sleeps.append(s)
        calls["n"] += 1
        with clean_db.begin() as c:  # імітуємо, що минув час: відро поповнилось
            c.execute(
                text(
                    "UPDATE knowledge.rate_buckets SET updated_at = updated_at - interval '300 seconds'"
                )
            )

    lim._sleep = fake_sleep
    lim.acquire("m", 4000)
    assert calls["n"] == 1
    assert 0 < sleeps[0] <= 2.0  # сон обмежений, щоб помітити повернені токени


def test_unknown_model_is_not_limited(clean_db: Engine) -> None:
    lim = PgTokenLimiter(
        clean_db, {"m": 1000}, sleep=lambda s: (_ for _ in ()).throw(AssertionError)
    )
    lim.acquire("other", 10**9)
    with clean_db.connect() as c:
        assert c.execute(text("SELECT count(*) FROM knowledge.rate_buckets")).scalar_one() == 0


def test_settle_corrects_estimate_and_caps_at_capacity(clean_db: Engine) -> None:
    lim = PgTokenLimiter(clean_db, {"m": 6000}, headroom=1.0, burst_s=50)
    lim.acquire("m", 3000)
    before = _level(clean_db, "m")
    lim.settle("m", estimated=3000, actual=3500)  # реально більше — списуємо різницю
    assert _level(clean_db, "m") == before - 500
    lim.settle("m", estimated=3000, actual=1)  # реально менше — повертаємо, але не вище місткості
    assert _level(clean_db, "m") <= 5000


def test_shared_bucket_across_limiters(clean_db: Engine) -> None:
    """Два «процеси» (окремі обмежувачі) ділять одне відро."""
    a = PgTokenLimiter(clean_db, {"m": 6000}, headroom=1.0, burst_s=50)
    b = PgTokenLimiter(clean_db, {"m": 6000}, headroom=1.0, burst_s=50)
    threads = [threading.Thread(target=x.acquire, args=("m", 2500)) for x in (a, b)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert _level(clean_db, "m") < 1100


def test_one_minute_never_exceeds_the_budget(clean_db: Engine) -> None:
    """Повне відро плюс поповнення за 60 с — рівно бюджет хвилини, а не вдвічі більше.

    Раніше місткість дорівнювала всьому бюджету: за хвилину проходило до 2·L
    (експеримент 10 — 1.33 млн токенів за 23 с при ліміті 1 млн).
    """
    lim = PgTokenLimiter(clean_db, {"m": 1_000_000}, headroom=0.9)
    cap, rate = lim._capacity("m"), lim._rate("m")
    assert cap == 150_000  # 10 с бюджету 900 тис./хв
    assert cap + 60 * rate == 900_000
    # Найбільший запит конвеєра (ground ≈70 тис.) вміщається в порожнє відро.
    assert cap > 70_000


def test_burst_must_be_inside_the_minute(clean_db: Engine) -> None:
    import pytest

    for bad in (0, 60, 90):
        with pytest.raises(ValueError):
            PgTokenLimiter(clean_db, {"m": 1000}, burst_s=bad)


def test_decision_client_acquires_estimate_and_settles_real_tokens() -> None:
    log: list[tuple[str, str, int, int]] = []

    class _Lim:
        def acquire(self, model: str, tokens: int) -> None:
            log.append(("acquire", model, tokens, 0))

        def settle(self, model: str, estimated: int, actual: int) -> None:
            log.append(("settle", model, estimated, actual))

    def create(**kw):
        return SimpleNamespace(
            answers={"q_0": SimpleNamespace(noul=0.7)},
            usage=SimpleNamespace(total_input_tokens=321),
        )

    dec = GeminiDecision(SimpleNamespace(decisions=SimpleNamespace(create=create)), limiter=_Lim())
    dec.yes_no(
        "Контекст", ["Питання?"], model="gemini-decision-1", meta=CallMeta(step="t", role="t")
    )
    est = estimate_decision_tokens("Контекст", {"q_0": {"instructions": "Питання?"}})
    assert log == [
        ("acquire", "gemini-decision-1", est, 0),
        ("settle", "gemini-decision-1", est, 321),
    ]
