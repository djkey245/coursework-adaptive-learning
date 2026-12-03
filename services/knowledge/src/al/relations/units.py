"""Завантаження ОЗ прогону з порядком у книзі, вікном екстракції та розділом."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from al.config import RunConfig
from al.db.models import Chunk, DocNode, Unit
from al.steps.bind import _chapter_node_map
from al.windows import plan_windows


@dataclass(frozen=True)
class UnitRec:
    id: uuid.UUID
    text: str
    quote: str
    type: str
    sphere_id: uuid.UUID
    # Позиція ОЗ у книзі: найменший ordinal чанків-доказів.
    order: int
    # Порядковий номер вікна екстракції, що містить перший чанк-доказ.
    window: int
    # Вузол рівня 1 — предок якоря вікна.
    chapter: uuid.UUID | None


def load_units(session: Session, run_id: uuid.UUID, cfg: RunConfig) -> list[UnitRec]:
    """ОЗ прогону (без відхилених), відсортовані за `order`, далі за `id`.

    Вікна будуються так само, як у `al.steps.extract`. ОЗ без чанків-доказів
    у прогоні пропускаються.
    """
    params = cfg.steps["extract"].params
    nodes = (
        session.execute(select(DocNode).where(DocNode.run_id == run_id).order_by(DocNode.ordinal))
        .scalars()
        .all()
    )
    children_by_parent: dict[uuid.UUID | None, list[DocNode]] = {}
    for n in nodes:
        children_by_parent.setdefault(n.parent_id, []).append(n)

    chunks = (
        session.execute(select(Chunk).where(Chunk.run_id == run_id).order_by(Chunk.ordinal))
        .scalars()
        .all()
    )
    chunks_by_node: dict[uuid.UUID, list[Chunk]] = {}
    for ch in chunks:
        chunks_by_node.setdefault(ch.doc_node_id, []).append(ch)

    roots = [n for n in nodes if n.parent_id is None]
    windows = plan_windows(
        roots,  # type: ignore[arg-type]
        children_by_parent,  # type: ignore[arg-type]
        chunks_by_node,  # type: ignore[arg-type]
        max_pages=int(params["max_pages"]),  # type: ignore[arg-type]
        merge=bool(params.get("merge_windows", True)),
    )
    chapter_of = _chapter_node_map(list(nodes))
    node_by_id = {n.id: n for n in nodes}
    ordinal_of = {ch.id: ch.ordinal for ch in chunks}
    window_of: dict[uuid.UUID, int] = {}
    chapter_of_window: dict[int, uuid.UUID | None] = {}
    for idx, w in enumerate(windows):
        anchor_id = w.anchor.id
        chapter_of_window[idx] = chapter_of.get(anchor_id) if anchor_id in node_by_id else None
        for ch in w.chunks:
            window_of[ch.id] = idx  # type: ignore[attr-defined]

    units = (
        session.execute(select(Unit).where(Unit.run_id == run_id, Unit.status != "rejected"))
        .scalars()
        .all()
    )
    result: list[UnitRec] = []
    for u in units:
        known = [cid for cid in (u.evidence_chunk_ids or []) if cid in ordinal_of]
        if not known:
            continue
        first = min(known, key=lambda cid: ordinal_of[cid])
        window = window_of[first]
        result.append(
            UnitRec(
                id=u.id,
                text=u.text,
                quote=u.quote,
                type=u.type,
                sphere_id=u.sphere_id,
                order=ordinal_of[first],
                window=window,
                chapter=chapter_of_window[window],
            )
        )
    result.sort(key=lambda r: (r.order, r.id))
    return result
