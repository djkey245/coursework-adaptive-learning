"""Тести воркера: claim з орендою, обробка, застряглі запуски, health."""

from __future__ import annotations

import threading
from collections import Counter
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text, update

from al.api.app import create_app
from al.config import load_config
from al.db.models import Book, PipelineRun, WorkerHeartbeat
from al.db.session import make_engine, session_scope
from al.pipeline import StepContext, create_run, make_clients
from al.worker import Worker

TOKEN = "test-token"


def _clients_factory(engine: Engine):
    cfg = load_config()
    return lambda rid: make_clients(engine, rid, cfg, dry_run=True)


def _make_runs(
    engine: Engine, n: int, *, sha: str = "w", profile: dict | None = None
) -> list[UUID]:
    cfg = load_config()
    ids: list[UUID] = []
    for i in range(n):
        with session_scope(engine) as s:
            book = Book(
                title=f"Книга {i}",
                source_path="/tmp/x.pdf",
                source_sha256=f"{sha}-{i}",
                format="pdf",
                language="uk",
            )
            s.add(book)
            s.flush()
            run = create_run(s, book, cfg)
            run.profile = profile if profile is not None else {"value": "default", "source": "api"}
            ids.append(run.id)
    return ids


def _worker(engine: Engine, wid: str = "w1", steps=None, **kw) -> Worker:
    kw.setdefault("idle_sleep", 0.01)
    return Worker(
        engine,
        worker_id=wid,
        clients_factory=_clients_factory(engine),
        steps=steps,
        **kw,
    )


def _get(engine: Engine, run_id: UUID) -> PipelineRun:
    with session_scope(engine) as s:
        run = s.get(PipelineRun, run_id)
        assert run is not None
        s.expunge(run)
        return run


def _steps(counter: Counter | None = None):
    def a(ctx: StepContext) -> dict:
        if counter is not None:
            counter[(str(ctx.run.id), "a")] += 1
        return {"ok": True}

    def b(ctx: StepContext) -> dict:
        if counter is not None:
            counter[(str(ctx.run.id), "b")] += 1
        return {"ok": True}

    return {"a": a, "b": b}


def test_claims_pending_and_finishes(clean_db: Engine) -> None:
    (rid,) = _make_runs(clean_db, 1)
    assert _worker(clean_db, steps=_steps()).run_once() is True
    run = _get(clean_db, rid)
    assert run.status == "done"
    assert run.claimed_by is None and run.lease_until is None


def test_run_once_without_work_returns_false(clean_db: Engine) -> None:
    assert _worker(clean_db, steps=_steps()).run_once() is False


def test_two_workers_never_share_a_run(clean_db: Engine) -> None:
    ids = _make_runs(clean_db, 3)
    counter: Counter = Counter()
    steps = _steps(counter)
    workers = [_worker(clean_db, f"w{i}", steps=steps) for i in range(2)]

    def loop(w: Worker) -> None:
        while w.run_once():
            pass

    threads = [threading.Thread(target=loop, args=(w,)) for w in workers]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    for rid in ids:
        assert _get(clean_db, rid).status == "done"
        assert counter[(str(rid), "a")] == 1
        assert counter[(str(rid), "b")] == 1


def test_expired_lease_is_reclaimed(clean_db: Engine) -> None:
    (rid,) = _make_runs(clean_db, 1)
    counter: Counter = Counter()
    steps = _steps(counter)
    with session_scope(clean_db) as s:
        run = s.get(PipelineRun, rid)
        assert run is not None
        run.status = "running"
        run.claimed_by = "dead"
        run.lease_until = datetime.now(UTC) - timedelta(seconds=10)
        run.steps = {"a": {"status": "done"}}
    assert _worker(clean_db, "w2", steps=steps).run_once() is True
    run = _get(clean_db, rid)
    assert run.status == "done"
    assert counter[(str(rid), "a")] == 0
    assert counter[(str(rid), "b")] == 1


def test_live_lease_is_not_taken(clean_db: Engine) -> None:
    (rid,) = _make_runs(clean_db, 1)
    with session_scope(clean_db) as s:
        run = s.get(PipelineRun, rid)
        assert run is not None
        run.status = "running"
        run.claimed_by = "other"
        run.lease_until = datetime.now(UTC) + timedelta(seconds=60)
    assert _worker(clean_db, steps=_steps()).claim_next() is None


def test_intake_claim_respected_until_expiry(clean_db: Engine) -> None:
    (rid,) = _make_runs(clean_db, 1)
    with session_scope(clean_db) as s:
        run = s.get(PipelineRun, rid)
        assert run is not None
        run.claimed_by = "api-intake"
        run.lease_until = datetime.now(UTC) + timedelta(seconds=300)
    w = _worker(clean_db, steps=_steps())
    assert w.claim_next() is None
    with session_scope(clean_db) as s:
        run = s.get(PipelineRun, rid)
        assert run is not None
        run.lease_until = datetime.now(UTC) - timedelta(seconds=1)
    assert w.claim_next() == rid
    run = _get(clean_db, rid)
    assert run.claimed_by == "w1"
    assert run.lease_until is not None and run.lease_until > datetime.now(UTC)


def test_waiting_run_polled_after_interval(clean_db: Engine) -> None:
    (rid,) = _make_runs(clean_db, 1)
    now = datetime.now(UTC)
    with session_scope(clean_db) as s:
        run = s.get(PipelineRun, rid)
        assert run is not None
        run.status = "waiting"
        run.progress = {"at": now.isoformat()}
    w = _worker(clean_db, steps=_steps(), poll_seconds=60)
    assert w.claim_next() is None
    with session_scope(clean_db) as s:
        run = s.get(PipelineRun, rid)
        assert run is not None
        run.progress = {"at": (now - timedelta(minutes=2)).isoformat()}
    assert w.claim_next() == rid


def test_stalled_run_marked_failed(clean_db: Engine) -> None:
    (rid,) = _make_runs(clean_db, 1)
    calls: list[int] = []

    def stub(engine, run_id, clients_factory, **kw):  # type: ignore[no-untyped-def]
        calls.append(1)
        with session_scope(engine) as s:
            return s.get(PipelineRun, run_id)  # лишається pending, кроки не змінились

    w = _worker(clean_db, steps=_steps(), run_pipeline_fn=stub)
    assert w.run_once() is True
    run = _get(clean_db, rid)
    assert run.status == "failed"
    assert run.progress["error"]["code"] == "stalled"
    assert run.progress["error"]["retryable"] is True
    assert run.claimed_by is None
    assert calls == [1]


def test_unexpected_exception_marks_worker_error_and_loop_survives(clean_db: Engine) -> None:
    (rid,) = _make_runs(clean_db, 1)

    def boom(*_a, **_k):  # type: ignore[no-untyped-def]
        raise RuntimeError("секрет")

    w = _worker(clean_db, steps=_steps(), run_pipeline_fn=boom)
    assert w.run_once() is True
    run = _get(clean_db, rid)
    assert run.status == "failed"
    assert run.claimed_by is None
    err = run.progress["error"]
    assert err["code"] == "worker_error" and err["retryable"] is True
    assert "секрет" not in err["message"]
    assert w.run_once() is False


def test_lease_renewed_while_processing(clean_db: Engine) -> None:
    (rid,) = _make_runs(clean_db, 1)
    seen: list[datetime] = []

    def slow(engine, run_id, clients_factory, **kw):  # type: ignore[no-untyped-def]
        import time

        with session_scope(engine) as s:
            run = s.get(PipelineRun, run_id)
            assert run is not None and run.lease_until is not None
            seen.append(run.lease_until)
        time.sleep(0.4)
        with session_scope(engine) as s:
            run = s.get(PipelineRun, run_id)
            assert run is not None and run.lease_until is not None
            seen.append(run.lease_until)
            run.status = "done"
            return run

    w = _worker(clean_db, steps=_steps(), run_pipeline_fn=slow, renew_seconds=0.05)
    assert w.run_once() is True
    assert seen[1] > seen[0]
    assert _get(clean_db, rid).claimed_by is None


def test_renewal_does_not_touch_foreign_claim(clean_db: Engine) -> None:
    (rid,) = _make_runs(clean_db, 1)
    w = _worker(clean_db, steps=_steps())
    with session_scope(clean_db) as s:
        run = s.get(PipelineRun, rid)
        assert run is not None
        run.status = "running"
        run.claimed_by = "someone-else"
        run.lease_until = datetime.now(UTC) + timedelta(seconds=5)
        before = run.lease_until
    assert w._renew(rid) is False
    assert _get(clean_db, rid).lease_until == before
    w._release(rid)
    assert _get(clean_db, rid).claimed_by == "someone-else"


def test_heartbeat_written(clean_db: Engine) -> None:
    w = _worker(clean_db, steps=_steps())
    w.run_once()
    with session_scope(clean_db) as s:
        beat = s.scalars(select(WorkerHeartbeat)).one()
        assert beat.worker_id == "w1"


def test_run_forever_stops(clean_db: Engine) -> None:
    (rid,) = _make_runs(clean_db, 1)
    stop = threading.Event()
    w = _worker(clean_db, steps=_steps())
    t = threading.Thread(target=w.run_forever, args=(stop,))
    t.start()
    for _ in range(200):
        if _get(clean_db, rid).status == "done":
            break
        stop.wait(0.05)
    stop.set()
    t.join(timeout=5)
    assert not t.is_alive()
    assert _get(clean_db, rid).status == "done"


def test_queue_position(clean_db: Engine) -> None:
    from al.progress import ProgressTracker

    ids = _make_runs(clean_db, 3)
    got = [ProgressTracker(clean_db, rid).snapshot().queue_position for rid in ids]
    assert got == [1, 2, 3]


@pytest.fixture()
def client(clean_db: Engine, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AL_SERVICE_TOKEN", TOKEN)
    app = create_app(clean_db)
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as c:
        yield c


def test_health_reports_worker(clean_db: Engine, client: TestClient) -> None:
    body = client.get("/v1/health").json()
    assert body["db"] is True and body["migrations"] is True
    assert body["worker"] == {"alive": False, "beat_at": None}
    _worker(clean_db, steps=_steps()).run_once()
    body = client.get("/v1/health").json()
    assert body["worker"]["alive"] is True
    assert body["worker"]["beat_at"]


def test_health_stale_heartbeat_not_alive(clean_db: Engine, client: TestClient) -> None:
    _worker(clean_db, steps=_steps()).run_once()
    with clean_db.begin() as conn:
        conn.execute(
            update(WorkerHeartbeat).values(beat_at=datetime.now(UTC) - timedelta(seconds=600))
        )
    assert client.get("/v1/health").json()["worker"]["alive"] is False


def test_health_migrations_false_when_revision_differs(
    clean_db: Engine, client: TestClient
) -> None:
    with clean_db.begin() as conn:
        old = conn.execute(text("SELECT version_num FROM knowledge.alembic_version")).scalar_one()
        conn.execute(text("UPDATE knowledge.alembic_version SET version_num = 'bogus'"))
    try:
        assert client.get("/v1/health").json()["migrations"] is False
    finally:
        with clean_db.begin() as conn:
            conn.execute(text("UPDATE knowledge.alembic_version SET version_num = :v"), {"v": old})


def test_health_db_down_is_503(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AL_SERVICE_TOKEN", TOKEN)
    dead = make_engine("postgresql+psycopg://x:y@127.0.0.1:1/none")
    with TestClient(create_app(dead), headers={"Authorization": f"Bearer {TOKEN}"}) as c:
        r = c.get("/v1/health")
    assert r.status_code == 503
    assert r.json() == {
        "code": "unhealthy",
        "message": "Сервіс тимчасово недоступний.",
        "details": {"db": False},
    }


def test_unhandled_exception_is_unified_500(clean_db: Engine, monkeypatch) -> None:
    monkeypatch.setenv("AL_SERVICE_TOKEN", TOKEN)
    app = create_app(clean_db)

    @app.get("/v1/_crash")
    def crash() -> None:
        raise RuntimeError("секрет")

    with TestClient(
        app, headers={"Authorization": f"Bearer {TOKEN}"}, raise_server_exceptions=False
    ) as c:
        r = c.get("/v1/_crash")
    assert r.status_code == 500
    assert r.json() == {
        "code": "internal_error",
        "message": "Внутрішня помилка сервісу.",
        "details": {},
    }


def test_lost_lease_writes_no_status(clean_db: Engine) -> None:
    (rid,) = _make_runs(clean_db, 1)

    def stolen(engine, run_id, clients_factory, **kw):  # type: ignore[no-untyped-def]
        import time

        with engine.begin() as conn:
            conn.execute(
                update(PipelineRun).where(PipelineRun.id == run_id).values(claimed_by="other")
            )
        time.sleep(0.4)  # renewer sees the loss
        with session_scope(engine) as s:
            return s.get(PipelineRun, run_id)  # pending, без прогресу

    w = _worker(clean_db, steps=_steps(), run_pipeline_fn=stolen, renew_seconds=0.05)
    assert w.run_once() is True
    run = _get(clean_db, rid)
    assert run.status == "pending"
    assert run.claimed_by == "other"
    assert not (run.progress or {}).get("error")


def test_already_done_run_not_reprocessed(clean_db: Engine) -> None:
    (rid,) = _make_runs(clean_db, 1)
    called: list[int] = []

    def fn(*_a, **_k):  # type: ignore[no-untyped-def]
        called.append(1)

    with session_scope(clean_db) as s:
        run = s.get(PipelineRun, rid)
        assert run is not None
        run.status = "done"
        run.claimed_by = "w1"
        run.lease_until = datetime.now(UTC) + timedelta(seconds=60)
    w = _worker(clean_db, steps=_steps(), run_pipeline_fn=fn)
    assert w.process(rid) == "done"
    assert called == []
    assert _get(clean_db, rid).claimed_by is None


def test_running_without_claim_is_claimed(clean_db: Engine) -> None:
    (rid,) = _make_runs(clean_db, 1)
    with session_scope(clean_db) as s:
        run = s.get(PipelineRun, rid)
        assert run is not None
        run.status = "running"
        run.claimed_by = None
        run.lease_until = None
    assert _worker(clean_db, steps=_steps()).claim_next() == rid


def test_cli_runs_without_profile_never_claimed(clean_db: Engine) -> None:
    pend, wait, runn = (_make_runs(clean_db, 1, sha=f"cli{i}", profile={})[0] for i in range(3))
    old = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
    with session_scope(clean_db) as s:
        w = s.get(PipelineRun, wait)
        assert w is not None
        w.status = "waiting"
        w.progress = {"at": old}
        r = s.get(PipelineRun, runn)
        assert r is not None
        r.status = "running"
    assert _worker(clean_db, steps=_steps()).claim_next() is None
    assert _get(clean_db, pend).status == "pending"


def _failing_steps(failing: str):
    def ok(_ctx: StepContext) -> dict:
        return {}

    def bad(_ctx: StepContext) -> dict:
        raise RuntimeError("бум")

    return {"ok": ok, failing: bad} if failing != "ok" else {"ok": bad}


def test_step_failure_keeps_step_error(clean_db: Engine) -> None:
    (rid,) = _make_runs(clean_db, 1)
    assert _worker(clean_db, steps=_failing_steps("extract")).run_once() is True
    run = _get(clean_db, rid)
    assert run.status == "failed"
    err = run.progress["error"]
    assert err["step"] == "extract"
    assert err["code"] == "step_failed"
    assert err["retryable"] is True


def test_ingest_failure_not_retryable(clean_db: Engine) -> None:
    (rid,) = _make_runs(clean_db, 1)
    assert _worker(clean_db, steps=_failing_steps("ingest")).run_once() is True
    err = _get(clean_db, rid).progress["error"]
    assert err["step"] == "ingest" and err["code"] == "step_failed"
    assert err["retryable"] is False


def test_non_step_exception_is_worker_error(clean_db: Engine) -> None:
    (rid,) = _make_runs(clean_db, 1)

    def boom(*_a, **_k):  # type: ignore[no-untyped-def]
        raise RuntimeError("не з кроку")

    assert _worker(clean_db, steps=_steps(), run_pipeline_fn=boom).run_once() is True
    err = _get(clean_db, rid).progress["error"]
    assert err["code"] == "worker_error" and err["retryable"] is True
