"""Тести резолвера якорів тесту рівня."""

from __future__ import annotations

from uuid import UUID, uuid4

import networkx as nx
from sqlalchemy.orm import Session

from al.config import load_config
from al.db.models import Book, DocNode
from al.graph import GraphView, SphereInfo
from al.pipeline import create_run
from al.quiz.resolve import node_spheres, normalize_history, resolve_anchor
from al.quiz.sources import toc_anchor


def _setup(session: Session):
    book = Book(
        title="К", source_path="/x.pdf", source_sha256=f"s-{uuid4()}", format="pdf", language="uk"
    )
    session.add(book)
    session.flush()
    run = create_run(session, book, load_config())

    def node(title, level, parent, ps, pe, ordinal):
        n = DocNode(
            run_id=run.id,
            parent_id=parent,
            level=level,
            ordinal=ordinal,
            title=title,
            page_start=ps,
            page_end=pe,
            char_start=0,
            char_end=1,
            path=title,
        )
        session.add(n)
        session.flush()
        return n

    root = node("К", 0, None, 1, 9, 0)
    ch = node("Розділ 1", 1, root.id, 1, 9, 1)
    arr = node("Масиви", 2, ch.id, 3, 4, 2)
    return run, root, ch, arr


def test_resolve_toc_anchor_page_tolerance(db_session: Session) -> None:
    run, _root, _ch, arr = _setup(db_session)
    assert resolve_anchor(db_session, run.id, toc_anchor(2, "1.1 Масиви")) == arr.id
    assert resolve_anchor(db_session, run.id, toc_anchor(5, "Масиви")) is None
    assert resolve_anchor(db_session, run.id, f"node:{arr.id}") == arr.id
    assert resolve_anchor(db_session, run.id, f"node:{uuid4()}") is None


def test_node_spheres_subtree(db_session: Session) -> None:
    _run, root, ch, arr = _setup(db_session)
    s1, s2, s3 = uuid4(), uuid4(), uuid4()

    def info(sid: UUID, node_id: UUID | None, order: int) -> SphereInfo:
        return SphereInfo(
            id=sid,
            name="n",
            description="",
            book_order=order,
            doc_node_id=node_id,
            unit_count=0,
            words=0,
        )

    graph = GraphView(
        spheres={s1: info(s1, arr.id, 0), s2: info(s2, ch.id, 1), s3: info(s3, None, 2)},
        prereq=nx.DiGraph(),
    )
    nodes = {n.id: n for n in (root, ch, arr)}
    assert node_spheres(graph, nodes, arr.id) == {s1}
    assert node_spheres(graph, nodes, ch.id) == {s1, s2}
    assert node_spheres(graph, nodes, root.id) == {s1, s2}


def test_normalize_history_maps_toc_to_node(db_session: Session) -> None:
    run, _root, _ch, arr = _setup(db_session)
    toc = toc_anchor(3, "Масиви")
    far = toc_anchor(8, "Інше")
    assert normalize_history(db_session, run.id, [toc, far, "node:abc"]) == [
        f"node:{arr.id}",
        far,
        "node:abc",
    ]


def test_node_spheres_by_chunk_nodes(db_session: Session) -> None:
    """Тема з кількох малих підрозділів прив'язана до розділу, але її фрагменти — у підрозділі.

    Відповідь на підрозділ має зачіпати таку тему (інакше тест рівня не дає `focus`).
    """
    _run, root, ch, arr = _setup(db_session)
    merged, other, elsewhere = uuid4(), uuid4(), uuid4()
    other_chapter = uuid4()

    def info(
        sid: UUID, chunk_nodes: frozenset[UUID], order: int, node_id: UUID | None = None
    ) -> SphereInfo:
        return SphereInfo(
            id=sid,
            name="n",
            description="",
            book_order=order,
            doc_node_id=node_id or ch.id,
            unit_count=0,
            words=0,
            chunk_node_ids=chunk_nodes,
        )

    graph = GraphView(
        spheres={
            merged: info(merged, frozenset({arr.id}), 0),
            other: info(other, frozenset(), 1),
            # Сфера іншого розділу, чий фрагмент випадково лежить у «Масивах» (як передмова).
            elsewhere: info(elsewhere, frozenset({arr.id}), 2, other_chapter),
        },
        prereq=nx.DiGraph(),
    )
    nodes = {n.id: n for n in (root, ch, arr)}
    assert node_spheres(graph, nodes, arr.id) == {merged}
    assert node_spheres(graph, nodes, ch.id) == {merged, other}
