"""Тести POST /v1/runs, GET /v1/runs/{id}, POST /v1/runs/{id}/retry."""

from __future__ import annotations

import io
import zipfile
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import UUID, uuid4

import pymupdf
import pytest
import yaml
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from al.api.app import create_app
from al.config import default_config_path
from al.db.models import Book, PipelineRun
from al.llm.base import RawClients
from al.llm.fakes import make_fake_raw_clients
from al.pipeline import make_clients
from al.profile import PROFILES
from al.progress import ProgressTracker, RunError
from al.storage import store_upload

TOKEN = "test-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


def make_pdf_bytes(*, text: bool = True, pages: int = 3, tag: str = "") -> bytes:
    doc = pymupdf.open()
    for i in range(pages):
        page = doc.new_page()
        if text:
            page.insert_htmlbox(
                (72, 72, 520, 700),
                f'<p style="font-size:12pt">Сторінка {i} {tag}. Національно-визвольна війна '
                "українського народу під проводом Богдана Хмельницького почалася у 1648 році, "
                "і ця подія змінила хід історії всієї Східної Європи надовго.</p>",
            )
    data = doc.tobytes()
    doc.close()
    return data


def make_epub_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0"?><container version="1.0" '
            'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
            '<rootfile full-path="content.opf" media-type="application/oebps-package+xml"/>'
            "</rootfiles></container>",
        )
    return buf.getvalue()


class Env:
    def __init__(self, client: TestClient, engine: Engine, raw: RawClients, storage: Path) -> None:
        self.client = client
        self.engine = engine
        self.raw = raw
        self.storage = storage

    def post(self, data: bytes, name: str = "book.pdf", **form: str) -> object:
        return self.client.post(
            "/v1/runs",
            files={"file": (name, data, "application/octet-stream")},
            data=form,
        )


@pytest.fixture()
def env(clean_db: Engine, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Env]:
    monkeypatch.setenv("AL_SERVICE_TOKEN", TOKEN)
    monkeypatch.setenv("AL_STORAGE_DIR", str(tmp_path / "storage"))
    raw = make_fake_raw_clients(dec_rule=lambda _c, _q: 0.9)

    def factory(run_id: UUID, cfg):  # type: ignore[no-untyped-def]
        return make_clients(clean_db, run_id, cfg, raw_clients=raw)

    app = create_app(clean_db, clients_factory=factory)
    with TestClient(app, headers=HEADERS) as client:
        yield Env(client, clean_db, raw, tmp_path / "storage")


def _run(engine: Engine, run_id: str | UUID) -> PipelineRun:
    with Session(engine) as s:
        run = s.get(PipelineRun, UUID(str(run_id)))
        assert run is not None
        s.expunge(run)
        return run


def test_create_run_auto_profile(env: Env) -> None:
    r = env.post(make_pdf_bytes())
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["profile"]["source"] == "auto"
    assert body["profile"]["value"] == "humanities"
    assert body["estimate"]["total_usd"] > 0
    assert body["progress"]["status"] == "pending"
    assert body["progress"]["run_id"] == body["run_id"]
    run = _run(env.engine, body["run_id"])
    assert run.status == "pending"
    assert run.claimed_by is None and run.lease_until is None
    assert run.profile["value"] == "humanities"
    assert len(list((env.storage / "books").glob("*.pdf"))) == 1
    assert run.progress["status"] == "pending"
    assert len(env.raw.dec.calls) == 1  # type: ignore[attr-defined]
    # Прогноз часу (ADR-0019): обсяг і виміряний розбір файлу, ETA у черзі — з них.
    assert run.eta_inputs is not None
    assert run.eta_inputs["chars"] == body["estimate"]["chars"]
    assert run.eta_inputs["pages"] == body["estimate"]["pages"]
    assert run.eta_inputs["parse_seconds"] >= 0
    assert run.expected_seconds is not None and run.expected_seconds > 0
    assert body["progress"]["eta"]["seconds_left"] == round(run.expected_seconds)


def test_create_run_explicit_profile_skips_detection(env: Env) -> None:
    r = env.post(make_pdf_bytes(), profile="humanities")
    assert r.status_code == 202, r.text
    assert r.json()["profile"] == {
        "value": "humanities",
        "source": "explicit",
        "p_humanities": None,
    }
    assert env.raw.dec.calls == []  # type: ignore[attr-defined]


def test_create_run_epub_is_detected_by_content(env: Env) -> None:
    # Валідний за зовнішньою ознакою, але без змісту: має бути 422, не 500.
    r = env.post(make_epub_bytes(), name="x.bin", profile="default")
    assert r.status_code == 422
    assert r.json()["code"] in ("unsupported_format", "scan_not_supported")


@pytest.mark.parametrize("data", [b"just plain text, not a pdf at all", b""])
def test_unsupported_format(env: Env, data: bytes) -> None:
    r = env.post(data, name="book.pdf")
    assert r.status_code == 422
    assert r.json()["code"] == "unsupported_format"
    assert r.json()["message"] == "Підтримуються лише PDF з текстовим шаром та EPUB."


def test_corrupt_pdf_is_unsupported_format(env: Env) -> None:
    r = env.post(b"%PDF-1.4\ngarbage garbage", name="book.pdf")
    assert r.status_code == 422
    assert r.json()["code"] == "unsupported_format"


def test_scan_rejected(env: Env) -> None:
    r = env.post(make_pdf_bytes(text=False), profile="default")
    assert r.status_code == 422
    assert r.json()["code"] == "scan_not_supported"
    assert r.json()["message"] == (
        "Схоже, це скан без текстового шару. Такі файли поки не підтримуються."
    )
    with Session(env.engine) as s:
        assert s.scalar(select(func.count()).select_from(PipelineRun)) == 0


def test_book_too_large(env: Env, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    raw = yaml.safe_load(default_config_path().read_text(encoding="utf-8"))
    raw.setdefault("limits", {})["max_pages"] = 2
    cfg = tmp_path / "small.yaml"
    cfg.write_text(yaml.safe_dump(raw, allow_unicode=True), encoding="utf-8")
    monkeypatch.setitem(PROFILES, "default", cfg)
    r = env.post(make_pdf_bytes(pages=3), profile="default")
    assert r.status_code == 422
    assert r.json()["code"] == "book_too_large"
    assert r.json()["message"] == "Книга завелика для обробки: 3 стор., а обробляємо до 2 стор."
    assert r.json()["details"]["limit"] == 2


def test_cost_over_limit(env: Env, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    raw = yaml.safe_load(default_config_path().read_text(encoding="utf-8"))
    raw.setdefault("limits", {})["max_cost_usd"] = 1e-9
    cfg = tmp_path / "cheap.yaml"
    cfg.write_text(yaml.safe_dump(raw, allow_unicode=True), encoding="utf-8")
    monkeypatch.setitem(PROFILES, "default", cfg)
    r = env.post(make_pdf_bytes(), profile="default")
    assert r.status_code == 422
    body = r.json()
    assert body["code"] == "cost_over_limit"
    assert body["message"] == "Оцінка вартості обробки перевищує ліміт."
    assert body["details"]["estimate_usd"] > body["details"]["limit_usd"]
    with Session(env.engine) as s:
        run = s.scalars(select(PipelineRun)).one()
        assert run.status == "failed"
        assert run.claimed_by is None
        assert run.progress["error"]["code"] == "cost_over_limit"
        assert run.progress["error"]["retryable"] is False


def test_same_book_twice_concurrently(env: Env) -> None:
    data = make_pdf_bytes(tag="race")

    def go(_: int) -> object:
        return env.post(data, profile="default")

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(go, range(2)))
    assert [r.status_code for r in results] == [202, 202]
    ids = {r.json()["run_id"] for r in results}
    books = {r.json()["book_id"] for r in results}
    assert len(ids) == 2 and len(books) == 1
    with Session(env.engine) as s:
        assert s.scalar(select(func.count()).select_from(Book)) == 1
        assert s.scalar(select(func.count()).select_from(PipelineRun)) == 2


def test_get_run_404(env: Env) -> None:
    r = env.client.get(f"/v1/runs/{uuid4()}")
    assert r.status_code == 404
    assert r.json()["code"] == "run_not_found"


def test_get_run_returns_snapshot(env: Env) -> None:
    created = env.post(make_pdf_bytes(), profile="default").json()
    r = env.client.get(f"/v1/runs/{created['run_id']}")
    assert r.status_code == 200
    body = r.json()
    assert body["run_id"] == created["run_id"]
    assert body["status"] == "pending"
    assert body["queue_position"] == 1
    assert body["seq"] >= 1


def _fail_run(env: Env, *, retryable: bool = True) -> str:
    run_id = env.post(make_pdf_bytes(), profile="default").json()["run_id"]
    with Session(env.engine) as s:
        run = s.get(PipelineRun, UUID(run_id))
        run.status = "failed"
        run.steps = {
            "ingest": {"status": "done"},
            "tree": {"status": "done"},
            "extract": {"status": "failed", "error": "boom"},
        }
        s.commit()
    ProgressTracker(env.engine, UUID(run_id)).run_status(
        "failed",
        RunError(step="extract", code="step_failed", message="boom", retryable=retryable),
    )
    return run_id


def test_retry_only_failed(env: Env) -> None:
    run_id = env.post(make_pdf_bytes(), profile="default").json()["run_id"]
    r = env.client.post(f"/v1/runs/{run_id}/retry")
    assert r.status_code == 409
    assert r.json()["code"] == "run_not_failed"
    assert env.client.post(f"/v1/runs/{uuid4()}/retry").status_code == 404


def test_retry_resets_failed_step(env: Env) -> None:
    run_id = _fail_run(env)
    r = env.client.post(f"/v1/runs/{run_id}/retry")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "pending"
    assert body["error"] is None
    run = _run(env.engine, run_id)
    assert run.status == "pending"
    assert "extract" not in run.steps
    assert run.steps["ingest"]["status"] == "done" and run.steps["tree"]["status"] == "done"
    assert run.claimed_by is None


def test_retry_not_retryable(env: Env) -> None:
    run_id = _fail_run(env, retryable=False)
    r = env.client.post(f"/v1/runs/{run_id}/retry")
    assert r.status_code == 409
    assert r.json()["code"] == "not_retryable"
    assert _run(env.engine, run_id).status == "failed"


def test_store_upload_atomic_and_idempotent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AL_STORAGE_DIR", str(tmp_path))
    p1 = store_upload(b"abc", ".pdf")
    p2 = store_upload(io.BytesIO(b"abc"), "pdf")
    assert p1 == p2 and p1.parent == tmp_path / "books" and p1.suffix == ".pdf"
    assert p1.read_bytes() == b"abc"
    assert [p.name for p in (tmp_path / "books").iterdir()] == [p1.name]


@pytest.mark.parametrize(
    ("status", "code"),
    [(400, "bad_request"), (413, "payload_too_large"), (415, "unsupported_media_type")],
)
def test_http_errors_are_ukrainian(api_client: TestClient, status: int, code: str) -> None:
    from fastapi import HTTPException

    @api_client.app.get(f"/v1/_h{status}")
    def boom() -> None:
        raise HTTPException(status, "english detail")

    r = api_client.get(f"/v1/_h{status}")
    assert r.status_code == status
    assert r.json()["code"] == code
    assert "english" not in r.json()["message"]


def test_intake_failure_marks_run_failed(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_a: object, **_k: object) -> None:
        raise RuntimeError("estimate broke")

    monkeypatch.setattr("al.api.runs.estimate", boom)
    with pytest.raises(RuntimeError):
        env.post(make_pdf_bytes(), profile="default")
    run = _only_run(env.engine)
    assert run.status == "failed"
    assert run.claimed_by is None and run.lease_until is None
    assert run.progress["error"]["code"] == "intake_failed"
    assert run.progress["error"]["retryable"] is False


def test_profile_detection_failure_is_visible(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_a: object, **_k: object) -> None:
        raise RuntimeError("model down")

    monkeypatch.setattr(env.raw.dec, "yes_no", boom)
    r = env.post(make_pdf_bytes())
    assert r.status_code == 503
    body = r.json()
    assert body["code"] == "profile_detection_failed"
    assert body["message"].startswith("Не вдалося автоматично визначити тип книги.")
    run = _only_run(env.engine)
    assert body["details"]["run_id"] == str(run.id)
    assert run.status == "failed"
    assert run.claimed_by is None
    assert run.profile == {}
    assert run.progress["error"]["code"] == "profile_detection_failed"


def _only_run(engine: Engine) -> PipelineRun:
    with Session(engine) as s:
        run = s.scalars(select(PipelineRun)).one()
        s.expunge(run)
        return run


def test_retry_requires_error_info(env: Env) -> None:
    run_id = env.post(make_pdf_bytes(), profile="default").json()["run_id"]
    with Session(env.engine) as s:
        run = s.get(PipelineRun, UUID(run_id))
        run.status = "failed"
        run.progress = {**run.progress, "status": "failed", "error": {}}
        s.commit()
    r = env.client.post(f"/v1/runs/{run_id}/retry")
    assert r.status_code == 409 and r.json()["code"] == "not_retryable"
    assert _run(env.engine, run_id).status == "failed"


def test_retry_requires_profile(env: Env) -> None:
    run_id = _fail_run(env)
    with Session(env.engine) as s:
        run = s.get(PipelineRun, UUID(run_id))
        run.profile = {}
        s.commit()
    r = env.client.post(f"/v1/runs/{run_id}/retry")
    assert r.status_code == 409 and r.json()["code"] == "not_retryable"
    assert _run(env.engine, run_id).status == "failed"


def test_get_run_status_wins_over_stale_snapshot(env: Env) -> None:
    run_id = env.post(make_pdf_bytes(), profile="default").json()["run_id"]
    ProgressTracker(env.engine, UUID(run_id)).run_status("running")
    with Session(env.engine) as s:
        run = s.get(PipelineRun, UUID(run_id))
        run.status = "done"
        s.commit()
    body = env.client.get(f"/v1/runs/{run_id}").json()
    assert body["status"] == "done"
    assert body["active"] == []
    assert body["steps_done"] == body["step_count"]
    assert body["queue_position"] is None


def test_unauthenticated_docs_are_not_public(env: Env) -> None:
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert env.client.get(path, headers={"Authorization": ""}).status_code == 404


def test_unsupported_format_keeps_file_of_existing_book(env: Env) -> None:
    data = make_pdf_bytes()
    assert env.post(data, profile="default").status_code == 202
    (stored,) = (env.storage / "books").glob("*.pdf")
    # той самий вміст під хибним розширенням не повинен стерти файл наявної книги
    from al.api import runs as runs_mod

    orig = runs_mod._load_validated

    def bad(path, cfg):  # type: ignore[no-untyped-def]
        raise runs_mod.ApiError("unsupported_format", "x", status=422)

    runs_mod._load_validated = bad
    try:
        r = env.post(data, profile="default")
    finally:
        runs_mod._load_validated = orig
    assert r.status_code == 422
    assert stored.exists()


def test_end_to_end_create_work_read(env: Env) -> None:
    import time

    from al.config import load_config
    from al.pipeline import StepContext
    from al.worker import Worker

    t0 = time.monotonic()
    created = env.post(make_pdf_bytes(), profile="default").json()
    run_id = created["run_id"]

    def stub(_ctx: StepContext) -> dict:
        return {}

    cfg = load_config()
    worker = Worker(
        env.engine,
        worker_id="e2e",
        clients_factory=lambda rid: make_clients(env.engine, rid, cfg, dry_run=True),
        steps={"a": stub, "b": stub},
        idle_sleep=0.01,
    )
    assert worker.run_once() is True
    body = env.client.get(f"/v1/runs/{run_id}").json()
    assert body["status"] == "done"
    assert body["steps_done"] == body["step_count"] or body["error"] is None
    assert env.client.get(f"/v1/runs/{run_id}/report").status_code == 200
    assert env.client.get(f"/v1/runs/{run_id}/graph").status_code == 200
    assert time.monotonic() - t0 < 5


def test_retry_commit_failure_keeps_error_and_allows_second_retry(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_id = _fail_run(env)
    real_commit = Session.commit

    def boom(self: Session) -> None:
        raise RuntimeError("commit впав")

    monkeypatch.setattr(Session, "commit", boom)
    with pytest.raises(RuntimeError):
        env.client.post(f"/v1/runs/{run_id}/retry")
    monkeypatch.setattr(Session, "commit", real_commit)
    run = _run(env.engine, run_id)
    assert run.status == "failed"
    assert run.progress["error"]["retryable"] is True
    r = env.client.post(f"/v1/runs/{run_id}/retry")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "pending" and r.json()["error"] is None
