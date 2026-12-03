"""Тести завантаження ОЗ з порядком у книзі та вікном екстракції."""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from al.config import load_config
from al.db.models import Book, Chunk, DocNode, PipelineRun, Sphere, Unit
from al.relations.units import load_units


def test_units_get_book_order_and_window(db_session: Session) -> None:
    cfg = load_config()
    cfg.steps["extract"].params["max_pages"] = 1

    book = Book(
        title="Історія",
        source_path="/tmp/rel.pdf",
        source_sha256=f"rel-{uuid.uuid4().hex}",
        format="pdf",
        language="uk",
    )
    db_session.add(book)
    db_session.flush()
    run = PipelineRun(book_id=book.id, config={}, config_hash="h", status="running")
    db_session.add(run)
    db_session.flush()

    nodes = []
    for i in range(2):
        nodes.append(
            DocNode(
                run_id=run.id,
                level=1,
                ordinal=i,
                title=f"Розділ {i + 1}",
                page_start=i + 1,
                page_end=i + 1,
                char_start=i * 100,
                char_end=(i + 1) * 100,
                path=f"Історія > Розділ {i + 1}",
            )
        )
    db_session.add_all(nodes)
    db_session.flush()

    chunks = [
        Chunk(
            run_id=run.id,
            doc_node_id=nodes[i].id,
            ordinal=i,
            text=f"Текст розділу {i + 1}.",
            prefix=nodes[i].path,
            page_start=i + 1,
            page_end=i + 1,
        )
        for i in range(2)
    ]
    db_session.add_all(chunks)
    db_session.flush()

    sphere = Sphere(
        run_id=run.id,
        name="С",
        description="Д",
        language="uk",
        doc_node_id=nodes[0].id,
        book_order=0,
    )
    db_session.add(sphere)
    db_session.flush()

    def _unit(text: str, ev: list[uuid.UUID], status: str = "proposed") -> Unit:
        return Unit(
            run_id=run.id,
            sphere_id=sphere.id,
            type="fact",
            text=text,
            language="uk",
            quote="Текст",
            evidence_chunk_ids=ev,
            status=status,
        )

    u1 = _unit("Пізніша", [chunks[1].id])
    u2 = _unit("Свіжіша", [chunks[0].id])
    u3 = _unit("Відхилена", [chunks[0].id], status="rejected")
    db_session.add_all([u1, u2, u3])
    db_session.flush()

    res = load_units(db_session, run.id, cfg)

    assert [u.id for u in res] == [u2.id, u1.id]
    assert res[0].window == 0
    assert res[1].window == 1
    assert res[0].chapter == nodes[0].id
    assert res[1].chapter == nodes[1].id
    assert res[0].sphere_id == sphere.id
