"""Читалка: текст сторінок книги й PDF-вирізка оригіналу."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from al.api.app import create_app
from al.db.models import Book, Page, PipelineRun
from api.test_book import make_mini
from api.test_runs import make_pdf_bytes

TOKEN = "reader-token"


@pytest.fixture()
def client(clean_db: Engine, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("AL_SERVICE_TOKEN", TOKEN)
    with TestClient(create_app(clean_db), headers={"Authorization": f"Bearer {TOKEN}"}) as c:
        yield c


def _book(
    engine: Engine, tmp_path: Path, *, fmt: str = "pdf", pages: int = 6, status: str = "done"
):  # type: ignore[no-untyped-def]
    m = make_mini(engine, status=status)
    tmp_path.mkdir(exist_ok=True)
    path = tmp_path / "book.pdf"
    path.write_bytes(make_pdf_bytes(pages=pages))
    with Session(engine) as s:
        run = s.get(PipelineRun, m.run_id)
        assert run is not None
        book = s.get(Book, run.book_id)
        assert book is not None
        book.source_path = str(path)
        book.format = fmt
        s.add_all(
            Page(run_id=run.id, page_no=n, text=f"Текст сторінки {n}") for n in range(1, pages + 1)
        )
        s.commit()
    return m


def test_pages_text_range(client: TestClient, clean_db: Engine, tmp_path: Path) -> None:
    m = _book(clean_db, tmp_path)
    r = client.get(f"/v1/runs/{m.run_id}/pages", params={"start": 2, "end": 9})
    assert r.status_code == 200
    body = r.json()
    assert (body["format"], body["page_count"], body["start"], body["end"]) == ("pdf", 6, 2, 6)
    assert [p["page_no"] for p in body["pages"]] == [2, 3, 4, 5, 6]
    assert body["pages"][0]["text"] == "Текст сторінки 2"


def test_pages_bad_range(client: TestClient, clean_db: Engine, tmp_path: Path) -> None:
    m = _book(clean_db, tmp_path)
    assert (
        client.get(f"/v1/runs/{m.run_id}/pages", params={"start": 7, "end": 8}).json()["code"]
        == "bad_range"
    )
    assert (
        client.get(f"/v1/runs/{m.run_id}/pages", params={"start": 4, "end": 2}).status_code == 422
    )


def test_pages_pdf_excerpt(client: TestClient, clean_db: Engine, tmp_path: Path) -> None:
    m = _book(clean_db, tmp_path)
    r = client.get(f"/v1/runs/{m.run_id}/pages.pdf", params={"start": 3, "end": 4})
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/pdf"
    with pymupdf.open(stream=r.content, filetype="pdf") as doc:
        assert doc.page_count == 2
        assert "Сторінка 2" in doc[0].get_text()  # make_pdf_bytes нумерує з 0


def test_pages_pdf_errors(client: TestClient, clean_db: Engine, tmp_path: Path) -> None:
    epub = _book(clean_db, tmp_path, fmt="epub")
    r = client.get(f"/v1/runs/{epub.run_id}/pages.pdf", params={"start": 1, "end": 2})
    assert (r.status_code, r.json()["code"]) == (409, "not_pdf")

    pending = _book(clean_db, tmp_path / "pending", status="running")
    r = client.get(f"/v1/runs/{pending.run_id}/pages.pdf", params={"start": 1, "end": 2})
    assert (r.status_code, r.json()["code"]) == (409, "run_not_ready")
