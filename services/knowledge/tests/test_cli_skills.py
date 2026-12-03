"""CLI `al skills`: донавичення старого запуску без розділу `steps.skills`."""

from __future__ import annotations

import uuid

from sqlalchemy import Engine, func, select
from typer.testing import CliRunner

from al.cli import app
from al.config import PIPELINE_STEPS, load_config
from al.db.models import Book, DocNode, PipelineRun, Skill, Sphere
from al.db.session import session_scope

STEPS_DONE = {n: {"status": "done"} for n in PIPELINE_STEPS if n != "skills"}


def test_cli_skills_backfills_old_run(clean_db: Engine, monkeypatch) -> None:
    monkeypatch.setenv("AL_DATABASE_URL", clean_db.url.render_as_string(hide_password=False))
    cfg = load_config().model_dump(mode="json")
    del cfg["steps"]["skills"]
    with session_scope(clean_db) as s:
        book = Book(
            title="Книга",
            source_path="/tmp/cli-skills.pdf",
            source_sha256=f"cs-{uuid.uuid4().hex}",
            format="pdf",
            language="uk",
        )
        s.add(book)
        s.flush()
        run = PipelineRun(
            book_id=book.id,
            config=cfg,
            config_hash="h",
            status="done",
            steps={k: dict(v) for k, v in STEPS_DONE.items()},
        )
        s.add(run)
        s.flush()
        node = DocNode(
            run_id=run.id,
            level=1,
            ordinal=0,
            title="Розділ",
            page_start=1,
            page_end=1,
            char_start=0,
            char_end=10,
            path="Розділ",
        )
        s.add(node)
        s.flush()
        for i in range(8):
            s.add(
                Sphere(
                    run_id=run.id,
                    name=f"Сфера {i}",
                    description="Опис",
                    language="uk",
                    book_order=i,
                    doc_node_id=node.id,
                )
            )
        run_id = run.id

    res = CliRunner().invoke(app, ["skills", "--run", str(run_id), "--dry-run"])
    assert res.exit_code == 0, res.output

    with session_scope(clean_db) as s:
        run = s.get(PipelineRun, run_id)
        assert run is not None
        assert "skills" in run.config["steps"]
        assert run.status == "done"
        n = s.execute(
            select(func.count()).select_from(Skill).where(Skill.run_id == run_id)
        ).scalar_one()
        assert n >= 5
