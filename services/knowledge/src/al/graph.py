"""Знімок графа знань запуску (GraphView) і розв'язання канонічних ID."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from uuid import UUID

import networkx as nx
from sqlalchemy import select
from sqlalchemy.orm import Session

from al.db.models import Chunk, DocNode, Sphere, SphereChunk, SphereEdge, Unit


@dataclass
class UnitInfo:
    id: UUID
    type: str
    text: str
    quote: str
    page_start: int
    page_end: int
    chunk_id: UUID | None


@dataclass
class SphereInfo:
    id: UUID
    name: str
    description: str
    book_order: int
    doc_node_id: UUID | None
    unit_count: int
    words: int
    units: list[UnitInfo] = field(default_factory=list)
    # Вузли дерева фрагментів сфери: точніші за `doc_node_id`, коли сферу виділено з вікна
    # кількох малих підрозділів і прив'язано до спільного розділу.
    chunk_node_ids: frozenset[UUID] = frozenset()


@dataclass(frozen=True)
class Chapter:
    """Розділ книги: вузол дерева першого рівня (під коренем-книгою)."""

    id: UUID
    ordinal: int
    title: str


@dataclass
class GraphView:
    spheres: dict[UUID, SphereInfo]
    prereq: nx.DiGraph
    # sphere_id → розділ, до якого належить вузол дерева сфери (для етапів за розділами).
    chapters: dict[UUID, Chapter] = field(default_factory=dict)

    def ancestors(self, ids: Iterable[UUID]) -> set[UUID]:
        """Усі передумови вказаних сфер (без самих вказаних сфер)."""
        result: set[UUID] = set()
        for sid in ids:
            if sid in self.prereq:
                result.update(nx.ancestors(self.prereq, sid))
        return result

    def depth(self) -> dict[UUID, int]:
        """Найдовший шлях від коренів (in_degree == 0) для кожної сфери графа."""
        depths: dict[UUID, int] = {}
        for node in nx.topological_sort(self.prereq):
            preds = list(self.prereq.predecessors(node))
            depths[node] = 0 if not preds else max(depths[p] + 1 for p in preds)
        return depths

    def reduced(self) -> nx.DiGraph:
        """Транзитивна редукція графа передумов (лише для відображення)."""
        red = nx.transitive_reduction(self.prereq)
        for u, v in red.edges():
            if self.prereq.has_edge(u, v):
                red[u][v].update(self.prereq[u][v])
        return red


def canonical_id(session: Session, sphere_id: UUID) -> UUID:
    """Повертає канонічний ID сфери, проходячи ланцюжок merged_into."""
    cur_id = sphere_id
    visited: set[UUID] = set()
    while True:
        if cur_id in visited:
            raise ValueError(f"Цикл у merged_into для сфери {sphere_id}")
        visited.add(cur_id)
        row = session.execute(
            select(Sphere.id, Sphere.merged_into).where(Sphere.id == cur_id)
        ).first()
        if row is None:
            raise KeyError(f"Сферу {sphere_id} не знайдено")
        if row.merged_into is None:
            return row.id
        cur_id = row.merged_into


def load_graph(session: Session, run_id: UUID) -> GraphView:
    """Завантажує знімок канонічного графа запуску: сфери, ОЗ і прийняті передумови."""
    spheres_rows = (
        session.execute(
            select(Sphere)
            .where(
                Sphere.run_id == run_id,
                Sphere.merged_into.is_(None),
                Sphere.status != "rejected",
            )
            .order_by(Sphere.book_order)
        )
        .scalars()
        .all()
    )
    chunks = session.execute(select(Chunk).where(Chunk.run_id == run_id)).scalars().all()
    chunk_by_id = {c.id: c for c in chunks}

    units = (
        session.execute(select(Unit).where(Unit.run_id == run_id, Unit.status != "rejected"))
        .scalars()
        .all()
    )
    units_by_sphere: dict[UUID, list[UnitInfo]] = {}
    ev_chunks_by_sphere: dict[UUID, set[UUID]] = {}
    for u in units:
        cid = u.evidence_chunk_ids[0] if u.evidence_chunk_ids else None
        ch = chunk_by_id.get(cid) if cid is not None else None
        p_start = ch.page_start if ch is not None else 1
        p_end = ch.page_end if ch is not None else 1
        units_by_sphere.setdefault(u.sphere_id, []).append(
            UnitInfo(
                id=u.id,
                type=u.type,
                text=u.text,
                quote=u.quote,
                page_start=p_start,
                page_end=p_end,
                chunk_id=cid,
            )
        )
        for ecid in u.evidence_chunk_ids:
            if ecid in chunk_by_id:
                ev_chunks_by_sphere.setdefault(u.sphere_id, set()).add(ecid)

    sc_rows = (
        session.execute(
            select(SphereChunk).where(
                SphereChunk.run_id == run_id, SphereChunk.status != "rejected"
            )
        )
        .scalars()
        .all()
    )
    bound_chunks_by_sphere: dict[UUID, set[UUID]] = {}
    for sc in sc_rows:
        if sc.chunk_id in chunk_by_id:
            bound_chunks_by_sphere.setdefault(sc.sphere_id, set()).add(sc.chunk_id)

    spheres: dict[UUID, SphereInfo] = {}
    g = nx.DiGraph()
    for s in spheres_rows:
        u_list = units_by_sphere.get(s.id, [])
        c_ids = bound_chunks_by_sphere.get(s.id) or ev_chunks_by_sphere.get(s.id, set())
        words = sum(len(chunk_by_id[cid].text.split()) for cid in c_ids if cid in chunk_by_id)
        spheres[s.id] = SphereInfo(
            id=s.id,
            name=s.name,
            description=s.description,
            book_order=s.book_order,
            doc_node_id=s.doc_node_id,
            unit_count=len(u_list),
            words=words,
            units=u_list,
            chunk_node_ids=frozenset(
                chunk_by_id[cid].doc_node_id for cid in c_ids if cid in chunk_by_id
            ),
        )
        g.add_node(s.id, name=s.name, book_order=s.book_order)

    edges = (
        session.execute(
            select(SphereEdge).where(
                SphereEdge.run_id == run_id,
                SphereEdge.type == "prerequisite",
                SphereEdge.status.in_(("proposed", "approved")),
            )
        )
        .scalars()
        .all()
    )
    for e in edges:
        if e.src_id in spheres and e.dst_id in spheres:
            g.add_edge(e.src_id, e.dst_id, p=e.p, edge_id=e.id)

    return GraphView(spheres=spheres, prereq=g, chapters=_load_chapters(session, run_id, spheres))


def _load_chapters(
    session: Session, run_id: UUID, spheres: dict[UUID, SphereInfo]
) -> dict[UUID, Chapter]:
    """Для кожної сфери — розділ книги (рівень 1, або рівень 2, якщо на рівні 1 великі частини)."""
    rows = session.execute(
        select(DocNode.id, DocNode.parent_id, DocNode.level, DocNode.ordinal, DocNode.title).where(
            DocNode.run_id == run_id
        )
    ).all()
    nodes = {r.id: r for r in rows}
    cache: dict[tuple[UUID, int], Chapter | None] = {}

    def ancestor_at(node_id: UUID, target_level: int) -> Chapter | None:
        key = (node_id, target_level)
        if key in cache:
            return cache[key]
        cur, seen = nodes.get(node_id), set()
        while cur is not None and cur.level > target_level and cur.id not in seen:
            seen.add(cur.id)
            cur = nodes.get(cur.parent_id) if cur.parent_id else None
        res = (
            Chapter(id=cur.id, ordinal=cur.ordinal, title=cur.title)
            if cur is not None and cur.level == target_level
            else None
        )
        cache[key] = res
        return res

    l1 = {
        sid: ch
        for sid, info in spheres.items()
        if info.doc_node_id is not None and (ch := ancestor_at(info.doc_node_id, 1)) is not None
    }
    l2 = {
        sid: ch
        for sid, info in spheres.items()
        if info.doc_node_id is not None and (ch := ancestor_at(info.doc_node_id, 2)) is not None
    }
    l1_ids = {ch.id for ch in l1.values()}
    l2_ids = {ch.id for ch in l2.values()}
    # Якщо на рівні 1 лише кілька великих частин («Часть I/II/III»), а на рівні 2 — глави,
    # етапи роадмапу називаємо за главами, а не «Часть II · частина 1..6».
    if 0 < len(l1_ids) <= 5 and len(l2_ids) >= len(l1_ids) * 2:
        return {sid: l2.get(sid) or l1[sid] for sid in l1} | {
            sid: ch for sid, ch in l2.items() if sid not in l1
        }
    return l1
