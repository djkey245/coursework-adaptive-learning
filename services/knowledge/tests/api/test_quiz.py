"""Ендпоінт пакетів питань тесту рівня."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

import pymupdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from al.api.app import create_app
from al.config import load_config
from al.db.models import Book, PipelineRun
from al.llm.base import RawClients
from al.llm.fakes import make_fake_raw_clients
from al.pipeline import make_clients

TOKEN = "quiz-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


@dataclass
class Env:
    client: TestClient
    engine: Engine
    raw: RawClients
    root: Path


def _make_pdf(path: Path, *, toc: bool = True) -> None:
    doc = pymupdf.open()
    for n in range(1, 4):
        page = doc.new_page()
        page.insert_textbox(
            pymupdf.Rect(40, 40, 550, 800),
            f"Розділ {n}. Масиви зберігають елементи послідовно у пам'яті. " * 6,
            fontname="helv",
        )
    if toc:
        doc.set_toc([[1, "Розділ 1", 1], [2, "1.1 Масиви", 2], [1, "Розділ 2", 3]])
    doc.save(str(path))
    doc.close()


@pytest.fixture()
def env(clean_db: Engine, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Env]:
    monkeypatch.setenv("AL_SERVICE_TOKEN", TOKEN)
    raw = make_fake_raw_clients()

    def factory(run_id: UUID, c):  # type: ignore[no-untyped-def]
        return make_clients(clean_db, run_id, c, raw_clients=raw)

    app = create_app(clean_db, clients_factory=factory)
    with TestClient(app, headers=HEADERS) as client:
        yield Env(client, clean_db, raw, tmp_path)


def _run(
    env: Env,
    *,
    status: str = "pending",
    toc: bool = True,
    expected: float | None = None,
    chars: int | None = None,
) -> UUID:
    pdf = env.root / f"{uuid.uuid4().hex}.pdf"
    _make_pdf(pdf, toc=toc)
    cfg = load_config()
    cfg.quiz.min_section_chars = 0
    with Session(env.engine) as s:
        book = Book(
            title="Книга",
            source_path=str(pdf),
            source_sha256=uuid.uuid4().hex,
            format="pdf",
            language="uk",
        )
        s.add(book)
        s.flush()
        run = PipelineRun(
            book_id=book.id,
            config=cfg.model_dump(mode="json"),
            config_hash="h",
            status=status,
            expected_seconds=expected,
            eta_inputs={"chars": chars} if chars else None,
        )
        s.add(run)
        s.commit()
        return run.id


def _post(env: Env, run_id: UUID | str, **body):  # type: ignore[no-untyped-def]
    payload = {"goal": "навчитися"} | body
    return env.client.post(f"/v1/runs/{run_id}/quiz/batch", json=payload)


def test_batch_ok_hides_nothing_for_laravel(env: Env) -> None:
    rid = _run(env)
    res = _post(env, rid, size=2)
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "ok"
    assert "budget" not in data
    assert len(data["questions"]) == 2
    q = data["questions"][0]
    assert q["correct_index"] == 0 and q["anchor"].startswith("toc:v1:")
    assert len(q["options"]) == 4 and q["quote"] and q["section"]
    uuid.UUID(q["id"])


@pytest.mark.parametrize("status", ["pending", "running", "done"])
def test_batch_budget_required_and_max(env: Env, status: str) -> None:
    """Перший пакет: межа 12 і 5 обов'язкових незалежно від стану обробки (ADR-0026).

    Чи замовляти додаткові питання, вирішує Laravel за станом книги.
    """
    rid = _run(env, status=status, expected=75)
    res = _post(env, rid, first=True, size=2)
    assert res.status_code == 200
    assert (res.json()["budget"], res.json()["required"]) == (12, 5)


def test_chapters_from_bookmarks_while_processing(env: Env) -> None:
    rid = _run(env, status="running")
    res = env.client.get(f"/v1/runs/{rid}/quiz/chapters")
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "ok"
    # Лише перший рівень змісту: «1.1 Масиви» — підрозділ.
    assert [c["title"] for c in data["chapters"]] == ["Розділ 1", "Розділ 2"]
    assert all(c["anchor"].startswith("toc:v1:") for c in data["chapters"])


def test_chapters_not_ready_without_bookmarks(env: Env) -> None:
    rid = _run(env, toc=False)
    res = env.client.get(f"/v1/runs/{rid}/quiz/chapters")
    assert res.json() == {"status": "not_ready", "chapters": []}


def test_batch_not_ready_without_bookmarks(env: Env) -> None:
    rid = _run(env, toc=False)
    res = _post(env, rid)
    assert res.status_code == 200
    assert res.json() == {"status": "not_ready", "retry_after": 15}


def test_batch_failed_run_409(env: Env) -> None:
    rid = _run(env, status="failed")
    res = _post(env, rid)
    assert res.status_code == 409
    assert res.json()["code"] == "run_failed"


def test_batch_unknown_run_404(env: Env) -> None:
    res = _post(env, uuid.uuid4())
    assert res.status_code == 404
    assert res.json()["code"] == "run_not_found"


def test_batch_works_while_pending(env: Env) -> None:
    rid = _run(env, status="pending")
    res = _post(env, rid, size=3)
    assert res.json()["status"] == "ok"
    assert len(res.json()["questions"]) >= 2


def test_batch_history_excludes_used_sections(env: Env) -> None:
    rid = _run(env)
    first = _post(env, rid, size=1).json()["questions"]
    history = [{"anchor": q["anchor"], "stem": q["stem"], "correct": True} for q in first]
    second = _post(env, rid, size=1, history=history).json()["questions"]
    assert {q["anchor"] for q in second}.isdisjoint({q["anchor"] for q in first})


def test_batch_validation(env: Env) -> None:
    rid = _run(env)
    assert _post(env, rid, size=9).status_code == 422
    assert _post(env, rid, goal="").status_code == 422
