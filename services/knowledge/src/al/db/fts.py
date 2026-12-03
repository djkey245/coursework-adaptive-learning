"""Визначення конфігурації повнотекстового пошуку PostgreSQL.

Перевірка на образі pgvector/pgvector:pg17 (PostgreSQL 17, 2026-11-27):
SELECT cfgname FROM pg_ts_config -> 29 конфігурацій (arabic..yiddish, simple),
конфігурація 'ukrainian' ВІДСУТНЯ, тому фактично використовується 'simple' + pg_trgm.
"""

from __future__ import annotations

from sqlalchemy import Connection, text
from sqlalchemy.orm import Session


def detect_fts_config(conn: Connection | Session) -> str:
    """Повертає 'ukrainian', якщо конфігурація є в pg_ts_config, інакше 'simple'."""
    row = conn.execute(
        text("SELECT cfgname FROM pg_ts_config WHERE cfgname = 'ukrainian'")
    ).scalar_one_or_none()
    return "ukrainian" if row == "ukrainian" else "simple"
