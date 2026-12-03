from __future__ import annotations

import hashlib
import hmac
import json
import time
from datetime import UTC, datetime
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import Engine

from al.config import load_config
from al.db.models import Book, PipelineRun
from al.db.session import session_scope
from al.pipeline import create_run, make_clients, run_pipeline
from al.progress import ProgressTracker, RunProgress
from al.webhook import WebhookSink, sign, webhook_sink_from_env


def _progress(seq: int = 1, run_id=None) -> RunProgress:
    return RunProgress(run_id=run_id or uuid4(), seq=seq, at=datetime.now(UTC), status="running")


def test_sign_known_vector() -> None:
    body = b'{"a":1}'
    expected = hmac.new(b"s", b'1700000000.{"a":1}', hashlib.sha256).hexdigest()
    assert sign(body, 1700000000, "s") == f"sha256={expected}"


def test_sink_sends_signed_headers() -> None:
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(204)

    sink = WebhookSink(
        "http://laravel.test/hook",
        "sekret",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    p = _progress()
    sink(p)
    sink.flush(5)
    sink.close()
    assert len(seen) == 1
    req = seen[0]
    assert req.headers["content-type"] == "application/json"
    ts = int(req.headers["X-AL-Timestamp"])
    assert abs(ts - time.time()) < 30
    assert req.headers["X-AL-Signature"] == sign(req.content, ts, "sekret")
    assert RunProgress.model_validate(json.loads(req.content)) == p


def test_sink_retries_then_gives_up_silently() -> None:
    calls: list[int] = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(500)

    sink = WebhookSink(
        "http://x.test/h",
        "s",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        attempts=3,
        backoff=0,
    )
    sink(_progress())
    sink.flush(5)
    sink.close()
    assert len(calls) == 3


def test_sink_does_not_retry_client_errors() -> None:
    calls: list[int] = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(401)

    sink = WebhookSink(
        "http://x.test/h",
        "s",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        backoff=0,
    )
    sink(_progress())
    sink.flush(5)
    sink.close()
    assert len(calls) == 1


def test_call_does_not_block_on_slow_transport() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        time.sleep(0.5)
        return httpx.Response(204)

    sink = WebhookSink(
        "http://x.test/h",
        "s",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    t0 = time.monotonic()
    sink(_progress(1))
    sink(_progress(2))
    assert time.monotonic() - t0 < 0.2
    sink.flush(10)
    sink.close()


def test_coalesces_pending_events_per_run() -> None:
    run_id = uuid4()
    bodies: list[int] = []

    def handler(req: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(req.content)["seq"])
        time.sleep(0.2)
        return httpx.Response(204)

    sink = WebhookSink(
        "http://x.test/h",
        "s",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    sink(_progress(1, run_id))
    time.sleep(0.05)  # перша подія вже в польоті
    for seq in (2, 3, 4):
        sink(_progress(seq, run_id))
    sink.flush(10)
    sink.close()
    assert bodies[-1] == 4
    assert len(bodies) < 4


def test_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AL_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("AL_WEBHOOK_SECRET", raising=False)
    assert webhook_sink_from_env() is None
    monkeypatch.setenv("AL_WEBHOOK_URL", "http://x.test/h")
    with pytest.raises(RuntimeError, match="AL_WEBHOOK_SECRET"):
        webhook_sink_from_env()
    monkeypatch.setenv("AL_WEBHOOK_SECRET", "s")
    assert isinstance(webhook_sink_from_env(), WebhookSink)


def test_pipeline_survives_dead_webhook(clean_db: Engine) -> None:
    cfg = load_config()
    with session_scope(clean_db) as s:
        book = Book(
            title="Книга",
            source_path="/tmp/p.pdf",
            source_sha256="sha-webhook-1",
            format="pdf",
            language="uk",
        )
        s.add(book)
        s.flush()
        run_id = create_run(s, book, cfg).id

    def dead(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("мертвий вебхук", request=req)

    sink = WebhookSink(
        "http://dead.test/h",
        "s",
        client=httpx.Client(transport=httpx.MockTransport(dead)),
        backoff=0,
    )
    tracker = ProgressTracker(clean_db, run_id, sink=sink, min_interval=0.0)
    res = run_pipeline(
        clean_db,
        run_id,
        lambda rid: make_clients(clean_db, rid, cfg, dry_run=True),
        steps={"s1": lambda ctx: {"ok": True}, "s2": lambda ctx: {"ok": True}},
        queue=False,
        tracker=tracker,
    )
    sink.flush(10)
    sink.close()
    assert res.status == "done"
    with session_scope(clean_db) as s:
        run = s.get(PipelineRun, run_id)
        assert run.progress["status"] == "done"
