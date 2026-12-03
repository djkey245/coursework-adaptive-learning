"""Тест CLI funnel з інтерактивним вводом та фейками."""

from __future__ import annotations

import uuid
from datetime import date
from pathlib import Path

from sqlalchemy import Engine
from typer.testing import CliRunner

from al.cli import app
from al.config import load_config
from al.db.models import Book, Chunk, DocNode, PipelineRun, Sphere, SphereEdge, Unit
from al.db.session import session_scope
from al.funnel.questions import _GeneratedQuestionOut
from al.llm.base import Clients, ProbSource, YesNo
from al.llm.fakes import FakeEmbedding
from al.roadmap.model import FunnelAnswers


def test_cli_funnel_writes_valid_json(clean_db: Engine, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AL_DATABASE_URL", clean_db.url.render_as_string(hide_password=False))
    cfg = load_config()

    with session_scope(clean_db) as s:
        book = Book(
            title="Історія",
            source_path="/tmp/fn.pdf",
            source_sha256=f"fn-{uuid.uuid4().hex}",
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
        node = DocNode(
            run_id=run.id,
            level=1,
            ordinal=0,
            title="Р1",
            page_start=1,
            page_end=1,
            char_start=0,
            char_end=10,
            path="Історія > Р1",
        )
        s.add(node)
        s.flush()
        ch = Chunk(
            run_id=run.id,
            doc_node_id=node.id,
            ordinal=0,
            text="У 1648 році почалась Хмельниччина.",
            prefix=node.path,
            page_start=1,
            page_end=1,
        )
        s.add(ch)
        s.flush()

        s_pre = Sphere(
            run_id=run.id,
            name="Хмельниччина",
            description="Передумова",
            language="uk",
            book_order=0,
        )
        s_tgt = Sphere(
            run_id=run.id,
            name="Переяславська рада",
            description="Ціль",
            language="uk",
            book_order=1,
        )
        s_extra1 = Sphere(run_id=run.id, name="Ф1", description="1", language="uk", book_order=2)
        s_extra2 = Sphere(run_id=run.id, name="Ф2", description="2", language="uk", book_order=3)
        s_extra3 = Sphere(run_id=run.id, name="Ф3", description="3", language="uk", book_order=4)
        s.add_all([s_pre, s_tgt, s_extra1, s_extra2, s_extra3])
        s.flush()
        unit = Unit(
            run_id=run.id,
            sphere_id=s_pre.id,
            type="fact",
            text="Початок у 1648",
            language="uk",
            quote="У 1648 році почалась Хмельниччина.",
            evidence_chunk_ids=[ch.id],
        )
        s.add(unit)
        s.flush()
        s.add(
            SphereEdge(
                run_id=run.id,
                src_id=s_pre.id,
                dst_id=s_tgt.id,
                type="prerequisite",
                p=0.9,
            )
        )
        s.flush()
        run_id, s_pre_id, unit_id = run.id, s_pre.id, unit.id

    class _FakeGen:
        def generate(self, prompt, schema, *, model, meta, thinking=None):
            return _GeneratedQuestionOut(
                unit_id=str(unit_id),
                stem="Коли почалась Хмельниччина?",
                options=["1648", "1654", "1700", "1800"],
                correct_index=0,
            )

    class _FakeDec:
        def yes_no(self, context, questions, *, model, meta):
            if meta.step == "roadmap_targets":
                return [
                    YesNo(
                        p_yes=0.95 if "«Переяславська рада»" in q else 0.05,
                        source=ProbSource.native,
                    )
                    for q in questions
                ]
            return [
                YesNo(p_yes=0.9 if i == 0 else 0.1, source=ProbSource.native)
                for i in range(len(questions))
            ]

    monkeypatch.setattr(
        "al.cli.make_clients",
        lambda *_a, **_kw: Clients(gen=_FakeGen(), dec=_FakeDec(), emb=FakeEmbedding()),  # type: ignore[arg-type]
    )

    out_path = tmp_path / "funnel.json"
    res = CliRunner().invoke(
        app,
        ["funnel", str(run_id), "--out", str(out_path)],
        input="Хочу зрозуміти Переяславську раду\n4\n2027-02-01\n3\n1\n",
    )
    assert res.exit_code == 0, res.stdout
    parsed = FunnelAnswers.model_validate_json(out_path.read_text(encoding="utf-8"))
    assert parsed.goal == "Хочу зрозуміти Переяславську раду"
    assert parsed.hours_per_week == 4.0
    assert parsed.deadline == date(2027, 2, 1)
    assert parsed.purpose == "interest"
    assert s_pre_id in parsed.known
