"""Квіз за темою готової книги: 5 питань із фрагментів і ідей теми, без впливу на роадмап."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from al.api.app import create_app
from al.config import load_config
from al.db.models import Page, PipelineRun
from al.llm.fakes import make_fake_raw_clients
from al.pipeline import make_clients
from api.test_book import make_mini

TOKEN = "topic-token"


@pytest.fixture()
def client(clean_db: Engine, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("AL_SERVICE_TOKEN", TOKEN)
    raw = make_fake_raw_clients()

    def factory(run_id: UUID, c):  # type: ignore[no-untyped-def]
        return make_clients(clean_db, run_id, c, raw_clients=raw)

    app = create_app(clean_db, clients_factory=factory)
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as c:
        yield c


def _mini(engine: Engine, status: str = "done"):  # type: ignore[no-untyped-def]
    """Граф із test_book, але з повним конфігом запуску (там порожній)."""
    m = make_mini(engine, status=status)
    with Session(engine) as s:
        run = s.get(PipelineRun, m.run_id)
        assert run is not None
        run.config = load_config().model_dump(mode="json")
        s.commit()
    return m


def _post(client: TestClient, run_id: UUID, sphere_id: UUID | str, size: int = 5):  # type: ignore[no-untyped-def]
    return client.post(f"/v1/runs/{run_id}/spheres/{sphere_id}/quiz", json={"size": size})


def test_topic_quiz_five_questions_from_chunk(client: TestClient, clean_db: Engine) -> None:
    m = _mini(clean_db)
    res = _post(client, m.run_id, m.a)
    assert res.status_code == 200
    qs = res.json()["questions"]
    assert len(qs) == 5
    assert len({q["stem"] for q in qs}) == 5
    q = qs[0]
    assert len(q["options"]) == 4 and q["correct_index"] == 0
    assert q["quote"] and q["page_start"] == 3 and q["page_end"] == 4
    uuid.UUID(q["id"])


def test_topic_quiz_units_without_chunks_use_quotes(client: TestClient, clean_db: Engine) -> None:
    m = _mini(clean_db)
    res = _post(client, m.run_id, m.b, size=3)
    assert res.status_code == 200
    assert len(res.json()["questions"]) == 3


def test_topic_quiz_errors(client: TestClient, clean_db: Engine) -> None:
    m = _mini(clean_db)
    # Тема без ідей — питань немає.
    res = _post(client, m.run_id, m.c)
    assert res.status_code == 422 and res.json()["code"] == "quiz_unavailable"
    res = _post(client, m.run_id, uuid.uuid4())
    assert res.status_code == 404 and res.json()["code"] == "sphere_not_found"
    pending = _mini(clean_db, status="running")
    res = _post(client, pending.run_id, pending.a)
    assert res.status_code == 409 and res.json()["code"] == "run_not_ready"


def test_topic_quiz_uses_book_pages_of_topic(client: TestClient, clean_db: Engine) -> None:
    """Контекст — сторінки, на яких лежать ідеї теми (тут 3–4), а не лише фрагмент ідеї."""
    m = _mini(clean_db)
    with Session(clean_db) as s:
        s.add_all(
            Page(run_id=m.run_id, page_no=n, text=f"Повний текст сторінки номер {n} книги.")
            for n in range(1, 8)
        )
        s.commit()
    res = _post(client, m.run_id, m.a)
    assert res.status_code == 200
    qs = res.json()["questions"]
    assert len(qs) == 5
    assert {(q["page_start"], q["page_end"]) for q in qs} == {(3, 3), (4, 4)}
    assert all("Повний текст сторінки номер" in q["quote"] for q in qs)
