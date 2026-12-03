"""Експорт графа запуску у редагований YAML для створення еталона."""

from __future__ import annotations

from uuid import UUID

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from al.db.models import Book, Chunk, PipelineRun, Sphere, SphereEdge, Unit

HEADER_COMMENT = """# Еталон графа знань (експорт запуску).
# Як правити файл перед `al import-gold <run_id> <цей_файл>`:
# - Змінюйте `status` на `approved` або `rejected` для сфер, ОЗ і передумов.
# - Для додавання нової сфери, ОЗ чи передумови створіть елемент списку без поля `id`.
# - У нових передумовах `src` і `dst` можуть містити UUID або точну назву сфери.
"""


def export_run(session: Session, run_id: UUID) -> str:
    """Експортує канонічні сфери, ОЗ та всі кандидати prerequisite-ребер у YAML."""
    run = session.get(PipelineRun, run_id)
    if run is None:
        raise KeyError(f"Запуск {run_id} не знайдено")
    book = session.get(Book, run.book_id)
    assert book is not None

    spheres = (
        session.execute(
            select(Sphere)
            .where(Sphere.run_id == run_id, Sphere.merged_into.is_(None))
            .order_by(Sphere.book_order)
        )
        .scalars()
        .all()
    )
    units = (
        session.execute(
            select(Unit).where(Unit.run_id == run_id).order_by(Unit.created_at, Unit.id)
        )
        .scalars()
        .all()
    )
    chunks = session.execute(select(Chunk).where(Chunk.run_id == run_id)).scalars().all()
    chunk_by_id = {c.id: c for c in chunks}

    units_by_sphere: dict[UUID, list[Unit]] = {}
    for u in units:
        units_by_sphere.setdefault(u.sphere_id, []).append(u)

    edges = (
        session.execute(
            select(SphereEdge)
            .where(SphereEdge.run_id == run_id, SphereEdge.type == "prerequisite")
            .order_by(SphereEdge.created_at, SphereEdge.id)
        )
        .scalars()
        .all()
    )

    data = {
        "run_id": str(run_id),
        "book": book.title,
        "spheres": [
            {
                "id": str(s.id),
                "name": s.name,
                "description": s.description,
                "status": s.status,
                "units": [
                    {
                        "id": str(u.id),
                        "type": u.type,
                        "text": u.text,
                        "quote": u.quote,
                        "chunk_id": str(u.evidence_chunk_ids[0]) if u.evidence_chunk_ids else None,
                        "page": (
                            chunk_by_id[u.evidence_chunk_ids[0]].page_start
                            if u.evidence_chunk_ids and u.evidence_chunk_ids[0] in chunk_by_id
                            else 1
                        ),
                        "status": u.status,
                    }
                    for u in units_by_sphere.get(s.id, [])
                ],
            }
            for s in spheres
        ],
        "prerequisites": [
            {
                "id": str(e.id),
                "src": str(e.src_id),
                "dst": str(e.dst_id),
                "p": e.p,
                "status": e.status,
            }
            for e in edges
        ],
    }
    dumped = yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
    return HEADER_COMMENT + dumped
