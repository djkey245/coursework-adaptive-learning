"""Перетворення якорів розділів на вузли дерева запуску."""

from __future__ import annotations

from collections.abc import Mapping
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from al.db.models import DocNode
from al.graph import GraphView
from al.quiz.sources import title_digest

# Закладка й вузол дерева можуть різнитися на сторінку (початок розділу посеред сторінки).
PAGE_TOLERANCE = 1


def _parse_toc(anchor: str) -> tuple[int, str] | None:
    parts = anchor.split(":")
    if len(parts) != 4 or parts[0] != "toc" or parts[1] != "v1":
        return None
    try:
        return int(parts[2]), parts[3]
    except ValueError:
        return None


def resolve_anchor(session: Session, run_id: UUID, anchor: str) -> UUID | None:
    """Id `DocNode` запуску за якорем `node:<uuid>` чи `toc:v1:<стор>:<хеш>`; інакше `None`."""
    if anchor.startswith("node:"):
        try:
            node_id = UUID(anchor[5:])
        except ValueError:
            return None
        node = session.get(DocNode, node_id)
        return node.id if node is not None and node.run_id == run_id else None
    parsed = _parse_toc(anchor)
    if parsed is None:
        return None
    page, digest = parsed
    nodes = session.scalars(
        select(DocNode).where(DocNode.run_id == run_id, DocNode.parent_id.is_not(None))
    )
    best: tuple[int, int, UUID] | None = None
    for node in nodes:
        gap = abs(node.page_start - page)
        if gap > PAGE_TOLERANCE:
            continue
        if title_digest(node.title) != digest:
            continue
        # Найближча сторінка, за рівності — глибший вузол.
        key = (gap, -node.level)
        if best is None or key < best[:2]:
            best = (key[0], key[1], node.id)
    return best[2] if best is not None else None


def node_spheres(graph: GraphView, nodes: Mapping[UUID, DocNode], node_id: UUID) -> set[UUID]:
    """Сфери, прив'язані до вузла чи будь-якого його нащадка.

    Сферу, виділену з вікна кількох малих підрозділів, прив'язано до спільного розділу, а тест
    рівня питає про підрозділ. Тому сфера, прив'язана до предка вузла, теж зараховується, якщо
    її фрагменти лежать у піддереві вузла. Фрагменти сфер з інших гілок (передмова переказує
    всю книгу) не враховуються.
    """
    subtree = {node_id}
    changed = True
    while changed:
        changed = False
        for nid, node in nodes.items():
            if nid not in subtree and node.parent_id in subtree:
                subtree.add(nid)
                changed = True
    ancestors: set[UUID] = set()
    cur = nodes[node_id].parent_id if node_id in nodes else None
    while cur is not None and cur not in ancestors:
        ancestors.add(cur)
        cur = nodes[cur].parent_id if cur in nodes else None
    return {
        sid
        for sid, info in graph.spheres.items()
        if info.doc_node_id in subtree
        or (info.doc_node_id in ancestors and not info.chunk_node_ids.isdisjoint(subtree))
    }


def normalize_history(session: Session, run_id: UUID, anchors: list[str]) -> list[str]:
    """Замінює `toc:`-якорі на `node:`, якщо вони вже резолвяться у вузол дерева."""
    result: list[str] = []
    for anchor in anchors:
        if anchor.startswith("toc:"):
            node_id = resolve_anchor(session, run_id, anchor)
            result.append(f"node:{node_id}" if node_id is not None else anchor)
        else:
            result.append(anchor)
    return result
