"""Прапорець `--dry-run` для `al serve` і `al worker`: клієнти завжди фейкові."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import Engine
from typer.testing import CliRunner

import al.cli as cli
from al.config import load_config


@pytest.fixture
def captured(monkeypatch, clean_db: Engine) -> list[dict]:
    monkeypatch.setenv("AL_DATABASE_URL", clean_db.url.render_as_string(hide_password=False))
    calls: list[dict] = []

    def fake_make_clients(engine, run_id, cfg, **kw):
        calls.append(kw)
        return object()

    def fake_run_clients_factory(engine, *, dry_run=False):
        # Воркер бере конфіг із запуску (test_run_clients_factory); тут лише прапорець.
        return lambda run_id: fake_make_clients(engine, run_id, None, dry_run=dry_run)

    monkeypatch.setattr(cli, "make_clients", fake_make_clients)
    monkeypatch.setattr(cli, "run_clients_factory", fake_run_clients_factory)
    return calls


def test_serve_dry_run_passes_fake_factory(monkeypatch, captured) -> None:
    import uvicorn

    seen = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: seen.update(app=app))
    res = CliRunner().invoke(cli.app, ["serve", "--dry-run"])
    assert res.exit_code == 0, res.output
    factory = seen["app"].state.clients_factory
    assert factory is not None
    factory(uuid.uuid4(), load_config())
    assert captured == [{"dry_run": True}]


def test_serve_without_flag_has_no_factory(monkeypatch, captured) -> None:
    import uvicorn

    seen = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: seen.update(app=app))
    res = CliRunner().invoke(cli.app, ["serve"])
    assert res.exit_code == 0, res.output
    assert seen["app"].state.clients_factory is None


@pytest.mark.parametrize(("args", "expected"), [(["--dry-run"], True), ([], False)])
def test_worker_dry_run_flag(monkeypatch, captured, args, expected) -> None:
    import al.worker as worker_mod

    class FakeWorker:
        def __init__(self, engine, *, worker_id, clients_factory, sink):
            self.factory = clients_factory

        def run_forever(self, stop) -> None:
            self.factory(uuid.uuid4())

    monkeypatch.setattr(worker_mod, "Worker", FakeWorker)
    res = CliRunner().invoke(cli.app, ["worker", *args])
    assert res.exit_code == 0, res.output
    assert captured == [{"dry_run": expected}]


def test_dry_run_from_env_for_containers(monkeypatch, captured) -> None:
    """У контейнері прапорець вмикається змінною `AL_DRY_RUN=1` (compose без зміни команди)."""
    import uvicorn

    import al.worker as worker_mod

    seen = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: seen.update(app=app))

    class FakeWorker:
        def __init__(self, engine, *, worker_id, clients_factory, sink):
            self.factory = clients_factory

        def run_forever(self, stop) -> None:
            self.factory(uuid.uuid4())

    monkeypatch.setattr(worker_mod, "Worker", FakeWorker)
    monkeypatch.setenv("AL_DRY_RUN", "1")
    assert CliRunner().invoke(cli.app, ["serve"]).exit_code == 0
    assert seen["app"].state.clients_factory is not None
    assert CliRunner().invoke(cli.app, ["worker"]).exit_code == 0
    assert captured[-1] == {"dry_run": True}
