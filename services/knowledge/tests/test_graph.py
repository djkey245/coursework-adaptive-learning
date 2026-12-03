"""Тести GraphView: знімок, предки, глибина, транзитивна редукція та canonical_id."""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from al.db.models import Book, PipelineRun, Sphere, SphereEdge, Unit
from al.graph import canonical_id, load_graph


def test_graph_view_reduction_depth_and_merged_exclusion(db_session: Session) -> None:
    book = Book(
        title="Історія",
        source_path="/tmp/g.pdf",
        source_sha256=f"graph-{uuid.uuid4().hex}",
        format="pdf",
        language="uk",
    )
    db_session.add(book)
    db_session.flush()
    run = PipelineRun(book_id=book.id, config={}, config_hash="h", status="done")
    db_session.add(run)
    db_session.flush()

    sa = Sphere(run_id=run.id, name="A", description="A", language="uk", book_order=0)
    sb = Sphere(run_id=run.id, name="B", description="B", language="uk", book_order=1)
    sc = Sphere(run_id=run.id, name="C", description="C", language="uk", book_order=2)
    db_session.add_all([sa, sb, sc])
    db_session.flush()

    s_merged = Sphere(
        run_id=run.id,
        name="A_dup",
        description="dup",
        language="uk",
        book_order=3,
        merged_into=sa.id,
        status="rejected",
        status_reason="merged",
    )
    db_session.add(s_merged)
    db_session.flush()

    db_session.add(
        Unit(
            run_id=run.id,
            sphere_id=sa.id,
            type="fact",
            text="Факт",
            language="uk",
            quote="Цитата",
        )
    )
    db_session.add_all(
        [
            SphereEdge(run_id=run.id, src_id=sa.id, dst_id=sb.id, type="prerequisite", p=0.9),
            SphereEdge(run_id=run.id, src_id=sb.id, dst_id=sc.id, type="prerequisite", p=0.9),
            SphereEdge(run_id=run.id, src_id=sa.id, dst_id=sc.id, type="prerequisite", p=0.8),
        ]
    )
    db_session.flush()

    gv = load_graph(db_session, run.id)
    assert set(gv.spheres.keys()) == {sa.id, sb.id, sc.id}
    assert s_merged.id not in gv.spheres
    assert canonical_id(db_session, s_merged.id) == sa.id
    assert canonical_id(db_session, sa.id) == sa.id

    assert gv.prereq.has_edge(sa.id, sc.id)
    red = gv.reduced()
    assert not red.has_edge(sa.id, sc.id)
    assert red.has_edge(sa.id, sb.id)
    assert red.has_edge(sb.id, sc.id)

    assert gv.depth() == {sa.id: 0, sb.id: 1, sc.id: 2}
    assert gv.ancestors([sc.id]) == {sa.id, sb.id}
