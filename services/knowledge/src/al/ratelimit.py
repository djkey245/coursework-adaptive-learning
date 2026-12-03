"""Спільний обмежувач вхідних токенів за хвилину (TPM) на модель.

Ліміт Gemini рахується на проєкт, а не на процес: кілька книг, що обробляються
паралельно (різні процеси чи воркери черги), ділять один бюджет. Тому стан
«відра» токенів лежить у Postgres (`knowledge.rate_buckets`), а час береться
з годинника БД, однаковий для всіх процесів.

Алгоритм — token bucket. Бюджет хвилини `L = tpm * headroom` ділиться на місткість
відра `B = L * burst_s / 60` і поповнення `(L − B) / 60` за секунду: тоді в будь-якому
ковзному вікні 60 с проходить не більше `B + 60 · (L − B) / 60 = L` токенів. Раніше
місткість дорівнювала всьому `L` і поповнення теж `L` за хвилину, тож повне відро плюс
поповнення пропускали до 2·L за хвилину — і сервер знову тримав запити в черзі
(експеримент 10: 1.33 млн токенів за 23 с при ліміті 1 млн). Перед запитом береться оцінка його токенів; після відповіді
різниця з реальними токенами списується або повертається (`settle`), тож
похибка оцінки не накопичується. Коли токенів бракує, процес чекає локально,
а не в черзі сервера, де запити висіли 40–65 с (експеримент 05).
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from typing import Protocol

from sqlalchemy import Engine, text

# Частка ліміту, яку беремо собі: решта — запас на похибку оцінки й чужі запити.
DEFAULT_HEADROOM = 0.9
# Місткість відра в секундах бюджету: найбільший сплеск. Має вміщати найбільший
# запит (ground — до ≈70 тис. токенів, тобто ≈5 с при 900 тис./хв).
DEFAULT_BURST_S = 10.0
# Найдовший сон за раз: щоб помітити токени, повернені іншими процесами.
MAX_SLEEP_S = 2.0


class TokenLimiter(Protocol):
    def acquire(self, model: str, tokens: int) -> None: ...

    def settle(self, model: str, estimated: int, actual: int) -> None: ...


class NoLimiter:
    """Без обмежень (тести, dry-run, моделі без ліміту)."""

    def acquire(self, model: str, tokens: int) -> None:
        return None

    def settle(self, model: str, estimated: int, actual: int) -> None:
        return None


class PgTokenLimiter:
    def __init__(
        self,
        engine: Engine,
        tpm: Mapping[str, int],
        *,
        headroom: float = DEFAULT_HEADROOM,
        burst_s: float = DEFAULT_BURST_S,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._engine = engine
        self._tpm = {m: int(v) for m, v in tpm.items() if v and v > 0}
        self._headroom = headroom
        if not 0 < burst_s < 60:
            raise ValueError("burst_s має бути в (0, 60)")
        self._burst = burst_s / 60.0
        self._sleep = sleep

    def _budget(self, model: str) -> float:
        return self._tpm[model] * self._headroom

    def _capacity(self, model: str) -> float:
        return self._budget(model) * self._burst

    def _rate(self, model: str) -> float:
        """Поповнення за секунду: місткість + 60 с поповнення = бюджет хвилини."""
        return (self._budget(model) - self._capacity(model)) / 60.0

    def _take(self, model: str, tokens: float) -> float:
        """Пробує списати `tokens`; повертає 0 або скільки секунд чекати."""
        cap = self._capacity(model)
        rate = self._rate(model)
        with self._engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO knowledge.rate_buckets (model, tokens, updated_at) "
                    "VALUES (:m, :cap, clock_timestamp()) ON CONFLICT (model) DO NOTHING"
                ),
                {"m": model, "cap": cap},
            )
            level, elapsed = conn.execute(
                text(
                    "SELECT tokens, EXTRACT(EPOCH FROM clock_timestamp() - updated_at) "
                    "FROM knowledge.rate_buckets WHERE model = :m FOR UPDATE"
                ),
                {"m": model},
            ).one()
            level = min(cap, float(level) + max(0.0, float(elapsed)) * rate)
            wait = 0.0
            if level >= tokens:
                level -= tokens
            else:
                wait = (tokens - level) / rate
            conn.execute(
                text(
                    "UPDATE knowledge.rate_buckets SET tokens = :t, updated_at = clock_timestamp() "
                    "WHERE model = :m"
                ),
                {"t": level, "m": model},
            )
        return wait

    def acquire(self, model: str, tokens: int) -> None:
        if model not in self._tpm or tokens <= 0:
            return
        # Запит, більший за місткість відра, інакше чекав би вічно.
        need = min(float(tokens), self._capacity(model))
        while True:
            wait = self._take(model, need)
            if wait <= 0:
                return
            self._sleep(min(wait, MAX_SLEEP_S))

    def settle(self, model: str, estimated: int, actual: int) -> None:
        """Виправляє відро на різницю між оцінкою й реальними токенами відповіді."""
        if model not in self._tpm or actual <= 0 or actual == estimated:
            return
        with self._engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE knowledge.rate_buckets SET tokens = LEAST(:cap, tokens - :d) "
                    "WHERE model = :m"
                ),
                {"cap": self._capacity(model), "d": float(actual - estimated), "m": model},
            )
