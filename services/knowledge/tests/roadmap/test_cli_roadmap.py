"""Тест CLI roadmap (вихід з кодом 2 при нечіткій цілі)."""

from __future__ import annotations

import uuid
from pathlib import Path

from sqlalchemy import Engine
from typer.testing import CliRunner

from al.cli import app
from al.config import load_config
from al.db.models import Book, PipelineRun, Sphere
from al.db.session import session_scope
from al.roadmap.model import FunnelAnswers


def test_cli_roadmap_clarification_exit_code_2(
    clean_db: Engine, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("AL_DATABASE_URL", clean_db.url.render_as_string(hide_password=False))
    cfg = load_config()
    # З FakeDecision за замовчуванням p=0.5, ставимо високий поріг 0.99 -> spheres=[] -> needs_clarification=True
    cfg.roadmap.target_threshold = 0.99

    with session_scope(clean_db) as s:
        book = Book(
            title="Історія",
            source_path="/tmp/rm.pdf",
            source_sha256=f"rm-{uuid.uuid4().hex}",
            format="pdf",
            language="uk",
        )
        s.add(book)
        s.flush()
        run = PipelineRun(
            book_id=book.id,
            config=cfg.model_dump(mode="json"),
            config_hash="h",
            status="done",
        )
        s.add(run)
        s.flush()
        s.add(
            Sphere(
                run_id=run.id,
                name="Сфера",
                description="Опис",
                language="uk",
                book_order=0,
            )
        )
        run_id = run.id

    funnel_path = tmp_path / "funnel.json"
    funnel_path.write_text(
        FunnelAnswers(goal="Неясна ціль", hours_per_week=2.0).model_dump_json(),
        encoding="utf-8",
    )
    res = CliRunner().invoke(
        app,
        ["roadmap", str(run_id), "--funnel", str(funnel_path), "--dry-run"],
    )
    assert res.exit_code == 2
    assert "Уточніть ціль" in res.stdout
