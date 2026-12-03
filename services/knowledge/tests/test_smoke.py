"""Smoke-тести каркасу сервісу та розширень PostgreSQL."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session
from typer.testing import CliRunner

from al.cli import app


def test_cli_version() -> None:
    result = CliRunner().invoke(app, ["--version"])
    assert result.exit_code == 0
    assert "al 0.1.0" in result.stdout


def test_db_has_extensions(db_session: Session) -> None:
    exts = set(db_session.execute(text("SELECT extname FROM pg_extension")).scalars().all())
    assert "vector" in exts
    assert "pg_trgm" in exts
