"""Тести GraphView: знімок, предки, глибина, транзитивна редукція та canonical_id."""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from al.db.models import Book, DocNode, PipelineRun, Sphere, SphereEdge, Unit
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


def _seed_tree(
    db_session: Session,
    tree: list[tuple[str, int, str | None]],
    sphere_nodes: list[tuple[str, str]],
) -> tuple[PipelineRun, dict[str, Sphere]]:
    book = Book(
        title="Книга",
        source_path="/tmp/ch.pdf",
        source_sha256=f"ch-{uuid.uuid4().hex}",
        format="pdf",
        language="uk",
    )
    db_session.add(book)
    db_session.flush()
    run = PipelineRun(book_id=book.id, config={}, config_hash="h", status="done")
    db_session.add(run)
    db_session.flush()

    nodes: dict[str, DocNode] = {}
    for ordinal, (title, level, parent) in enumerate(tree):
        node = DocNode(
            run_id=run.id,
            parent_id=nodes[parent].id if parent else None,
            level=level,
            ordinal=ordinal,
            title=title,
            page_start=ordinal + 1,
            page_end=ordinal + 1,
            char_start=0,
            char_end=10,
            path=title,
        )
        db_session.add(node)
        db_session.flush()
        nodes[title] = node

    spheres: dict[str, Sphere] = {}
    for order, (name, node_title) in enumerate(sphere_nodes):
        sp = Sphere(
            run_id=run.id,
            doc_node_id=nodes[node_title].id,
            name=name,
            description=name,
            language="uk",
            book_order=order,
        )
        db_session.add(sp)
        db_session.flush()
        spheres[name] = sp
    return run, spheres


def test_load_graph_uses_level2_chapters_when_level1_has_parts(db_session: Session) -> None:
    tree = [
        ("Книга", 0, None),
        ("Частина I", 1, "Книга"),
        ("Глава 1", 2, "Частина I"),
        ("Глава 2", 2, "Частина I"),
        ("Підрозділ 2.1", 3, "Глава 2"),
        ("Частина II", 1, "Книга"),
        ("Глава 3", 2, "Частина II"),
        ("Глава 4", 2, "Частина II"),
    ]
    run, spheres = _seed_tree(
        db_session,
        tree,
        [("S1", "Глава 1"), ("S2", "Підрозділ 2.1"), ("S3", "Глава 3"), ("S4", "Глава 4")],
    )
    gv = load_graph(db_session, run.id)
    assert [gv.chapters[spheres[k].id].title for k in ("S1", "S2", "S3", "S4")] == [
        "Глава 1",
        "Глава 2",
        "Глава 3",
        "Глава 4",
    ]


def test_load_graph_keeps_level1_chapters_for_regular_tree(db_session: Session) -> None:
    tree: list[tuple[str, int, str | None]] = [("Книга", 0, None)]
    sphere_nodes: list[tuple[str, str]] = []
    for i in range(1, 7):
        ch = f"Розділ {i}"
        sub = f"Підрозділ {i}.1"
        tree.append((ch, 1, "Книга"))
        tree.append((sub, 2, ch))
        sphere_nodes.append((f"S{i}", sub))
    run, spheres = _seed_tree(db_session, tree, sphere_nodes)
    gv = load_graph(db_session, run.id)
    assert [gv.chapters[spheres[f"S{i}"].id].title for i in range(1, 7)] == [
        f"Розділ {i}" for i in range(1, 7)
    ]
