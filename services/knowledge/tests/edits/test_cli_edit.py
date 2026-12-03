"""Тести CLI edit з підтвердженням y/n та записом історії в overrides.json."""

from __future__ import annotations

import uuid
from pathlib import Path

from sqlalchemy import Engine
from typer.testing import CliRunner

from al.cli import app
from al.config import load_config
from al.db.models import Book, PipelineRun, Sphere
from al.db.session import session_scope
from al.edits.ops import MarkKnown
from al.edits.parse import _EditParseOut
from al.llm.base import Clients, ProbSource, YesNo
from al.llm.fakes import FakeEmbedding
from al.roadmap.model import FunnelAnswers, Overrides


def test_cli_edit_confirm_no_and_yes(clean_db: Engine, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AL_DATABASE_URL", clean_db.url.render_as_string(hide_password=False))
    cfg = load_config()

    with session_scope(clean_db) as s:
        book = Book(
            title="Історія",
            source_path="/tmp/ed.pdf",
            source_sha256=f"ed-{uuid.uuid4().hex}",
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
        sp = Sphere(
            run_id=run.id, name="Хмельниччина", description="Опис", language="uk", book_order=0
        )
        s.add(sp)
        s.flush()
        run_id, sp_id = run.id, sp.id

    funnel_path = tmp_path / "funnel.json"
    funnel_path.write_text(
        FunnelAnswers(goal="Хмельниччина", hours_per_week=3.0).model_dump_json(),
        encoding="utf-8",
    )
    ov_path = tmp_path / "overrides.json"

    class _FakeGen:
        def generate(self, prompt, schema, *, model, meta, thinking=None):
            return _EditParseOut(
                ops=[MarkKnown(sphere_id=sp_id)],
                explanation="Позначимо Хмельниччину як відому",
            )

    class _FakeDec:
        def yes_no(self, context, questions, *, model, meta):
            return [YesNo(p_yes=0.9, source=ProbSource.native) for _ in questions]

    monkeypatch.setattr(
        "al.cli.make_clients",
        lambda *_a, **_kw: Clients(gen=_FakeGen(), dec=_FakeDec(), emb=FakeEmbedding()),  # type: ignore[arg-type]
    )

    res_no = CliRunner().invoke(
        app,
        [
            "edit",
            str(run_id),
            "Я вже знаю Хмельниччину",
            "--funnel",
            str(funnel_path),
            "--overrides",
            str(ov_path),
        ],
        input="n\n",
    )
    assert res_no.exit_code == 0
    assert not ov_path.exists()

    res_yes = CliRunner().invoke(
        app,
        [
            "edit",
            str(run_id),
            "Я вже знаю Хмельниччину",
            "--funnel",
            str(funnel_path),
            "--overrides",
            str(ov_path),
        ],
        input="y\n",
    )
    assert res_yes.exit_code == 0
    saved = Overrides.model_validate_json(ov_path.read_text(encoding="utf-8"))
    assert sp_id in saved.known
    assert len(saved.history) == 1
    assert saved.history[0]["message"] == "Я вже знаю Хмельниччину"
