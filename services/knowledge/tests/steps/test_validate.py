"""Тести кроку validate: розрив циклів за мінімальним p і перевірка DAG."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from pathlib import Path

import networkx as nx
from sqlalchemy import select
from sqlalchemy.orm import Session

from al.config import RunConfig, load_config
from al.db.models import Book, PipelineRun, Sphere, SphereEdge, ValidationEvent
from al.graph import load_graph
from al.llm.base import Clients
from al.llm.fakes import FakeDecision, FakeEmbedding, FakeGenerative
from al.steps.validate import run_validate


@dataclass
class _Ctx:
    session: Session
    run: PipelineRun
    book: Book
    config: RunConfig
    clients: Clients
    source_path: Path

    def event(self, kind: str, payload: dict) -> None:
        self.session.add(
            ValidationEvent(run_id=self.run.id, step="validate", kind=kind, payload=payload)
        )


def test_validate_breaks_single_and_independent_cycles(db_session: Session) -> None:
    cfg = load_config()
    book = Book(
        title="Історія",
        source_path="/tmp/v.pdf",
        source_sha256=f"val-{uuid.uuid4().hex}",
        format="pdf",
        language="uk",
    )
    db_session.add(book)
    db_session.flush()
    run = PipelineRun(book_id=book.id, config={}, config_hash="h", status="running")
    db_session.add(run)
    db_session.flush()

    names = ["A", "B", "C", "X", "Y"]
    spheres = []
    for i, nm in enumerate(names):
        sp = Sphere(run_id=run.id, name=nm, description=nm, language="uk", book_order=i)
        db_session.add(sp)
        spheres.append(sp)
    db_session.flush()
    sa, sb, sc, sx, sy = spheres

    # Цикл 1: A->B (0.9), B->C (0.8), C->A (0.7) -> видаляється C->A
    # Цикл 2: X->Y (0.85), Y->X (0.65) -> видаляється Y->X
    edges = [
        SphereEdge(run_id=run.id, src_id=sa.id, dst_id=sb.id, type="prerequisite", p=0.9),
        SphereEdge(run_id=run.id, src_id=sb.id, dst_id=sc.id, type="prerequisite", p=0.8),
        SphereEdge(run_id=run.id, src_id=sc.id, dst_id=sa.id, type="prerequisite", p=0.7),
        SphereEdge(run_id=run.id, src_id=sx.id, dst_id=sy.id, type="prerequisite", p=0.85),
        SphereEdge(run_id=run.id, src_id=sy.id, dst_id=sx.id, type="prerequisite", p=0.65),
    ]
    db_session.add_all(edges)
    db_session.flush()

    ctx = _Ctx(
        session=db_session,
        run=run,
        book=book,
        config=cfg,
        clients=Clients(gen=FakeGenerative(), dec=FakeDecision(), emb=FakeEmbedding()),  # type: ignore[arg-type]
        source_path=Path("/tmp/v.pdf"),
    )
    stats = run_validate(ctx)  # type: ignore[arg-type]
    db_session.flush()

    assert stats["cycles_broken"] == 2
    gv = load_graph(db_session, run.id)
    assert nx.is_directed_acyclic_graph(gv.prereq)

    broken_events = (
        db_session.execute(
            select(ValidationEvent).where(
                ValidationEvent.run_id == run.id, ValidationEvent.kind == "cycle_broken"
            )
        )
        .scalars()
        .all()
    )
    assert len(broken_events) == 2
    assert any(set(ev.payload["cycle"]) == {"A", "B", "C"} for ev in broken_events)
    assert edges[2].status == "rejected"
    assert edges[2].status_reason == "cycle_break"
    assert edges[4].status == "rejected"
