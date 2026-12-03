"""Тести порівняння верифікаторів (decision проти generative)."""

from __future__ import annotations

import uuid

from sqlalchemy import Engine

from al.config import load_config
from al.db.models import Book, PipelineRun, Sphere, SphereEdge
from al.db.session import make_session_factory, session_scope
from al.gold.compare import compare_verifiers
from al.llm.base import RawClients
from al.llm.fakes import FakeDecision, FakeEmbedding, FakeGenerative
from al.llm.fallback import _YesNoBatchOut
from al.llm.journal import journaled


def test_compare_verifiers_returns_both_rows_with_cost(clean_db: Engine) -> None:
    cfg = load_config()
    with session_scope(clean_db) as s:
        book = Book(
            title="Історія",
            source_path="/tmp/cmp.pdf",
            source_sha256=f"cmp-{uuid.uuid4().hex}",
            format="pdf",
            language="uk",
        )
        s.add(book)
        s.flush()
        src_run = PipelineRun(
            book_id=book.id,
            config=cfg.model_dump(mode="json"),
            config_hash="h",
            status="done",
        )
        s.add(src_run)
        s.flush()
        sa = Sphere(run_id=src_run.id, name="A", description="A", language="uk", book_order=0)
        sb = Sphere(run_id=src_run.id, name="B", description="B", language="uk", book_order=1)
        s.add_all([sa, sb])
        s.flush()
        s.add(
            SphereEdge(
                run_id=src_run.id,
                src_id=sa.id,
                dst_id=sb.id,
                type="prerequisite",
                p=0.9,
                status="approved",
            )
        )
        run_id = src_run.id

    raw = RawClients(
        gen=FakeGenerative({"compare_generative": lambda _p: _YesNoBatchOut(probs=[0.9])}),
        dec=FakeDecision(lambda _c, _q: 0.9),
        emb=FakeEmbedding(),
    )
    clients = journaled(
        raw, make_session_factory(clean_db), run_id=run_id, prices=cfg.prices, cache=True
    )

    with session_scope(clean_db) as s:
        rep = compare_verifiers(s, run_id, clients, "gemini-3.5-flash-lite")

    assert len(rep.rows) == 2
    assert {r.name for r in rep.rows} == {"decision", "generative"}
    assert all(r.cost_usd > 0.0 for r in rep.rows)
    assert rep.rows[0].f1 == 1.0
