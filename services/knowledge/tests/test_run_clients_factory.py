"""Воркер будує клієнти моделей з конфігу запуску, а не з default.yaml."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import Engine

import al.pipeline as pipeline
from al.config import RunConfig, load_config
from al.db.session import session_scope
from al.pipeline import create_run, get_or_create_book, run_clients_factory


def _run_with(engine: Engine, tmp_path: Path, cfg: RunConfig) -> UUID:
    pdf = tmp_path / "book.pdf"
    pdf.write_bytes(b"%PDF-1.4 synthetic")
    with session_scope(engine) as s:
        book = get_or_create_book(s, pdf)
        return create_run(s, book, cfg).id


def test_factory_uses_run_config(
    clean_db: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    default = load_config()
    assert default.cache is True
    run_cfg = default.model_copy(update={"cache": False, "concurrency": 3})
    run_id = _run_with(clean_db, tmp_path, run_cfg)

    seen: dict[str, Any] = {}

    def fake_make_clients(engine: Engine, rid: UUID, config: RunConfig, **kw: Any) -> str:
        seen.update(rid=rid, config=config, kw=kw)
        return "clients"

    monkeypatch.setattr(pipeline, "make_clients", fake_make_clients)
    factory = run_clients_factory(clean_db, dry_run=True)

    assert factory(run_id) == "clients"
    assert seen["rid"] == run_id
    assert seen["config"].cache is False
    assert seen["config"].concurrency == 3
    assert seen["kw"] == {"dry_run": True}
