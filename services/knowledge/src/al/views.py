"""Моделі читання графа книги для API: звіт обробки, граф, картка сфери."""

from __future__ import annotations

from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from al.db.models import (
    AssocEdge,
    BookEntity,
    DocNode,
    SphereEdge,
    UnitEntity,
    UnitLink,
)
from al.graph import GraphView, SphereInfo, UnitInfo, load_graph


class Funnel(BaseModel):
    """Воронка обробки. Означення (як у мокапі `graph-2`):

    - `pages` — остання сторінка дерева змісту (`max(page_end)`);
    - `chunks` — усі фрагменти запуску;
    - `spheres` — живі сфери: не злиті й не відкинуті;
    - `spheres_merged` — сфери зі встановленим `merged_into`;
    - `units` — прийняті ОЗ у живих сферах;
    - `units_rejected` — усі ОЗ запуску зі статусом `rejected` (перевірка цитат);
    - `prerequisites` — прийняті ребра передумов між живими сферами;
    - `prerequisite_candidates` — `prerequisites` + відкинуті ребра передумов запуску.
    """

    pages: int
    chunks: int
    spheres: int
    spheres_merged: int
    units: int
    units_rejected: int
    prerequisites: int
    prerequisite_candidates: int


class SectionRow(BaseModel):
    """Розділ верхнього рівня дерева (`level == 1`).

    Сфера належить розділу, якщо її вузол змісту лежить у його піддереві.
    `units_per_10_pages` — прийняті ОЗ розділу на 10 сторінок (мінімум одна сторінка).
    `links` — прийняті передумови, що мають хоча б один кінець у розділі.
    """

    node_id: UUID
    title: str
    spheres: int
    units: int
    units_per_10_pages: float
    links: int


class ReportData(BaseModel):
    """Дані звіту обробки книги («як обробилася книга»).

    `warnings` — блок «що варто перевірити»: розділи без сфер, сфери без ОЗ,
    частка відкинутих ОЗ понад 30 %. `unit_types` рахує прийняті ОЗ живих сфер.
    `cost_usd` — сума `llm_calls` запуску. `entities` — `entities_summary` у
    серіалізованому вигляді (`top` — словники) або `None`.
    """

    funnel: Funnel
    by_section: list[SectionRow]
    unit_types: dict[str, int]
    cost_usd: float
    entities: dict[str, object] | None
    warnings: list[str]


class TreeNode(BaseModel):
    id: UUID
    parent_id: UUID | None
    level: int
    title: str
    page_start: int
    page_end: int


class SphereOut(BaseModel):
    id: UUID
    name: str
    description: str
    doc_node_id: UUID | None
    book_order: int
    unit_count: int


class UnitOut(BaseModel):
    id: UUID
    sphere_id: UUID
    type: str
    text: str
    quote: str
    page_start: int
    page_end: int
    chunk_id: UUID | None


class EdgeOut(BaseModel):
    """Ребро: `src` — передумова, `dst` — тема, що її потребує."""

    src: UUID
    dst: UUID
    type: str
    p: float | None


class AssocOut(BaseModel):
    src: UUID
    dst: UUID
    type: str


class EntityOut(BaseModel):
    id: UUID
    name: str
    kind: str
    unit_ids: list[UUID]


class PrecedesOut(BaseModel):
    src_unit: UUID
    dst_unit: UUID


class GraphPayload(BaseModel):
    tree: list[TreeNode]
    spheres: list[SphereOut]
    units: list[UnitOut]
    edges: list[EdgeOut]
    associations: list[AssocOut]
    entities: list[EntityOut] | None
    precedes: list[PrecedesOut] | None


class Neighbour(BaseModel):
    id: UUID
    name: str


class SphereCard(BaseModel):
    sphere: SphereOut
    units: list[UnitOut]
    prerequisites: list[Neighbour]
    dependents: list[Neighbour]


def sphere_out(s: SphereInfo) -> SphereOut:
    return SphereOut(
        id=s.id,
        name=s.name,
        description=s.description,
        doc_node_id=s.doc_node_id,
        book_order=s.book_order,
        unit_count=s.unit_count,
    )


def unit_out(sphere_id: UUID, u: UnitInfo) -> UnitOut:
    return UnitOut(
        id=u.id,
        sphere_id=sphere_id,
        type=u.type,
        text=u.text,
        quote=u.quote,
        page_start=u.page_start,
        page_end=u.page_end,
        chunk_id=u.chunk_id,
    )


def _ordered(gv: GraphView) -> list[SphereInfo]:
    return sorted(gv.spheres.values(), key=lambda s: s.book_order)


def build_graph_payload(session: Session, run_id: UUID) -> GraphPayload:
    """Граф книги без відкинутого: живі сфери, прийняті ОЗ і ребра між живими сферами."""
    gv = load_graph(session, run_id)
    live = set(gv.spheres)
    nodes = (
        session.execute(select(DocNode).where(DocNode.run_id == run_id).order_by(DocNode.ordinal))
        .scalars()
        .all()
    )
    spheres = _ordered(gv)
    units = [unit_out(s.id, u) for s in spheres for u in s.units]
    live_units = {u.id for u in units}

    edges = [
        EdgeOut(src=e.src_id, dst=e.dst_id, type=e.type, p=e.p)
        for e in session.execute(
            select(SphereEdge)
            .where(SphereEdge.run_id == run_id, SphereEdge.status != "rejected")
            .order_by(SphereEdge.created_at, SphereEdge.id)
        ).scalars()
        if e.src_id in live and e.dst_id in live
    ]
    assoc = [
        AssocOut(src=e.src_id, dst=e.dst_id, type=e.type)
        for e in session.execute(
            select(AssocEdge)
            .where(AssocEdge.run_id == run_id, AssocEdge.status != "rejected")
            .order_by(AssocEdge.created_at, AssocEdge.id)
        ).scalars()
        if e.src_id in live and e.dst_id in live
    ]

    entities: list[EntityOut] | None = None
    ent_rows = (
        session.execute(
            select(BookEntity).where(BookEntity.run_id == run_id).order_by(BookEntity.name)
        )
        .scalars()
        .all()
    )
    if ent_rows:
        by_entity: dict[UUID, set[UUID]] = {}
        for ent_id, unit_id in session.execute(
            select(UnitEntity.entity_id, UnitEntity.unit_id).where(
                UnitEntity.run_id == run_id, UnitEntity.entity_id.is_not(None)
            )
        ):
            if unit_id in live_units:
                by_entity.setdefault(ent_id, set()).add(unit_id)
        entities = [
            EntityOut(
                id=e.id, name=e.name, kind=e.kind, unit_ids=sorted(by_entity.get(e.id, ()), key=str)
            )
            for e in ent_rows
        ]

    links = (
        session.execute(
            select(UnitLink)
            .where(UnitLink.run_id == run_id, UnitLink.type == "precedes")
            .order_by(UnitLink.id)
        )
        .scalars()
        .all()
    )
    precedes: list[PrecedesOut] | None = None
    if links:
        precedes = [
            PrecedesOut(src_unit=lk.src_unit_id, dst_unit=lk.dst_unit_id)
            for lk in links
            if lk.src_unit_id in live_units and lk.dst_unit_id in live_units
        ]

    return GraphPayload(
        tree=[
            TreeNode(
                id=n.id,
                parent_id=n.parent_id,
                level=n.level,
                title=n.title,
                page_start=n.page_start,
                page_end=n.page_end,
            )
            for n in nodes
        ],
        spheres=[sphere_out(s) for s in spheres],
        units=units,
        edges=edges,
        associations=assoc,
        entities=entities,
        precedes=precedes,
    )


def build_sphere_card(session: Session, run_id: UUID, sphere_id: UUID) -> SphereCard | None:
    """Картка живої сфери запуску з сусідами за передумовами; `None`, якщо сфери немає."""
    gv = load_graph(session, run_id)
    s = gv.spheres.get(sphere_id)
    if s is None:
        return None

    def neighbours(ids: list[UUID]) -> list[Neighbour]:
        ordered = sorted((gv.spheres[i] for i in ids), key=lambda x: x.book_order)
        return [Neighbour(id=x.id, name=x.name) for x in ordered]

    return SphereCard(
        sphere=sphere_out(s),
        units=[unit_out(s.id, u) for u in s.units],
        prerequisites=neighbours(list(gv.prereq.predecessors(sphere_id))),
        dependents=neighbours(list(gv.prereq.successors(sphere_id))),
    )
