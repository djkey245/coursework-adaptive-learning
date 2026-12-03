"""Черга обробки книг: одночасно конвеєр виконується лише для однієї книги.

Ліміт TPM decision-моделі спільний на проєкт, тому дві книги паралельно не
пришвидшують обробку, а лише розтягують кожну (експеримент 05: дві книги по
98 с замість 20 с). Черга — це session-level advisory lock Postgres на окремому
з'єднанні: Postgres видає його чекачам по черзі, а якщо процес помре, з'єднання
закриється і замок звільниться сам. Advisory lock діє в межах однієї бази, тож
тестова база (`al_test`) не чекає на робочу.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, text

# Довільна стала ключа замка черги конвеєра (int8).
PIPELINE_LOCK_KEY = 0x414C5F504950  # "AL_PIP"


def queue_waiters(engine: Engine, key: int = PIPELINE_LOCK_KEY) -> int:
    """Скільки процесів зараз чекають на слот конвеєра."""
    with engine.connect() as conn:
        return int(
            conn.execute(
                text(
                    "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' "
                    "AND NOT granted AND database = "
                    "(SELECT oid FROM pg_database WHERE datname = current_database()) "
                    "AND objsubid = 1 AND ((classid::bigint << 32) | objid::bigint) = :k"
                ),
                {"k": key},
            ).scalar_one()
        )


@contextmanager
def pipeline_slot(
    engine: Engine,
    *,
    on_queued: Callable[[int], None] | None = None,
    key: int = PIPELINE_LOCK_KEY,
) -> Iterator[None]:
    """Займає єдиний слот конвеєра; якщо зайнято — чекає своєї черги.

    `on_queued(position)` викликається один раз перед очікуванням: position — номер
    у черзі (1 — наступний після поточної книги).
    """
    conn = engine.connect()
    try:
        got = conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": key}).scalar_one()
        conn.commit()
        if not got:
            if on_queued is not None:
                on_queued(queue_waiters(engine, key) + 1)
            conn.execute(text("SELECT pg_advisory_lock(:k)"), {"k": key})
            conn.commit()
        try:
            yield
        finally:
            conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": key})
            conn.commit()
    finally:
        conn.close()
