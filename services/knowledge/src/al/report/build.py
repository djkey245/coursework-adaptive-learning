"""Побудова самодостатнього HTML-звіту запуску конвеєра."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import UUID

from jinja2 import Environment, FileSystemLoader, select_autoescape
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from al.db.models import (
    AssocEdge,
    Book,
    BookEntity,
    Chunk,
    DocNode,
    LlmCall,
    PipelineRun,
    Sphere,
    SphereEdge,
    Unit,
    UnitEntity,
    UnitLink,
    ValidationEvent,
)
from al.graph import GraphView, load_graph
from al.service_sections import is_service_title
from al.views import Funnel, ReportData, SectionRow

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
TOP_ENTITIES = 10


def entities_summary(session: Session, run_id: UUID) -> dict[str, object] | None:
    """Зведення шару сутностей (ADR-0010); `None`, якщо в прогоні сутностей немає."""
    entities = (
        session.execute(select(BookEntity).where(BookEntity.run_id == run_id)).scalars().all()
    )
    if not entities:
        return None
    # Рахуються лише невідхилені ОЗ: крок entities відхилених не бере. Згадки — лише
    # прив'язані кроком entities до сутності (`entity_id IS NOT NULL`).
    n_units = session.scalar(
        select(func.count()).where(Unit.run_id == run_id, Unit.status != "rejected")
    )
    mention_rows = session.execute(
        select(UnitEntity.unit_id)
        .join(Unit, Unit.id == UnitEntity.unit_id)
        .where(
            UnitEntity.run_id == run_id,
            UnitEntity.entity_id.is_not(None),
            Unit.status != "rejected",
        )
    ).all()
    n_mentions = len(mention_rows)
    units_with = len({r.unit_id for r in mention_rows})
    n_precedes = session.scalar(
        select(func.count()).where(UnitLink.run_id == run_id, UnitLink.type == "precedes")
    )
    n_generic = sum(1 for e in entities if e.generic)
    top = sorted((e for e in entities if not e.generic), key=lambda e: (-e.n_units, e.name))
    return {
        "count": len(entities),
        "generic_share": n_generic / len(entities) * 100.0,
        "mentions_per_unit": n_mentions / n_units if n_units else 0.0,
        "units_with_share": units_with / n_units * 100.0 if n_units else 0.0,
        "precedes": int(n_precedes or 0),
        "top": top[:TOP_ENTITIES],
    }


def build_report(session: Session, run_id: UUID) -> str:
    """Формує повний самодостатній HTML-звіт для вказаного запуску."""
    run = session.get(PipelineRun, run_id)
    if run is None:
        raise KeyError(f"Запуск {run_id} не знайдено")
    book = session.get(Book, run.book_id)
    assert book is not None

    gv = load_graph(session, run_id)
    reduced = gv.reduced()
    data = compute_report_data(session, run_id, gv=gv)

    nodes = (
        session.execute(select(DocNode).where(DocNode.run_id == run_id).order_by(DocNode.ordinal))
        .scalars()
        .all()
    )

    all_spheres = session.execute(select(Sphere).where(Sphere.run_id == run_id)).scalars().all()
    sphere_name_by_id = {s.id: s.name for s in all_spheres}

    rejected_units = (
        session.execute(
            select(Unit)
            .where(Unit.run_id == run_id, Unit.status == "rejected")
            .order_by(Unit.created_at)
        )
        .scalars()
        .all()
    )
    rejected_edges = (
        session.execute(
            select(SphereEdge)
            .where(
                SphereEdge.run_id == run_id,
                SphereEdge.type == "prerequisite",
                SphereEdge.status == "rejected",
            )
            .order_by(SphereEdge.created_at)
        )
        .scalars()
        .all()
    )

    events = (
        session.execute(
            select(ValidationEvent)
            .where(ValidationEvent.run_id == run_id)
            .order_by(ValidationEvent.created_at)
        )
        .scalars()
        .all()
    )
    cycle_events = [e for e in events if e.kind == "cycle_broken"]

    assocs = (
        session.execute(
            select(AssocEdge).where(AssocEdge.run_id == run_id, AssocEdge.status != "rejected")
        )
        .scalars()
        .all()
    )

    llm_calls = session.execute(select(LlmCall).where(LlmCall.run_id == run_id)).scalars().all()
    cost_by_step: dict[str, dict[str, object]] = {}
    total_calls = len(llm_calls)
    cached_calls = 0
    for c in llm_calls:
        bucket = cost_by_step.setdefault(
            c.step,
            {
                "step": c.step,
                "calls": 0,
                "cached": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "cost_usd": 0.0,
            },
        )
        bucket["calls"] = int(bucket["calls"]) + 1
        if c.cached:
            bucket["cached"] = int(bucket["cached"]) + 1
            cached_calls += 1
        bucket["input_tokens"] = int(bucket["input_tokens"]) + c.input_tokens
        bucket["output_tokens"] = int(bucket["output_tokens"]) + c.output_tokens
        bucket["cost_usd"] = float(bucket["cost_usd"]) + c.cost_usd

    cache_rate = (cached_calls / total_calls * 100.0) if total_calls > 0 else 0.0

    # JSON графа для Cytoscape.js
    graph_nodes = [
        {
            "id": str(s.id),
            "name": s.name,
            "book_order": s.book_order,
            "unit_count": s.unit_count,
            "words": s.words,
        }
        for s in sorted(gv.spheres.values(), key=lambda x: x.book_order)
    ]
    graph_edges: list[dict[str, object]] = []
    for u, v, edge_attrs in gv.prereq.edges(data=True):
        is_hidden = not reduced.has_edge(u, v)
        graph_edges.append(
            {
                "source": str(u),
                "target": str(v),
                "p": edge_attrs.get("p"),
                "hidden": is_hidden,
            }
        )
    graph_json = json.dumps(
        {"nodes": graph_nodes, "edges": graph_edges},
        ensure_ascii=False,
    ).replace("</", "<\\/")

    tree_strategy = (run.steps or {}).get("tree", {}).get("stats", {}).get("strategy", "—")

    env = Environment(
        loader=FileSystemLoader(str(TEMPLATES_DIR)),
        autoescape=select_autoescape(["html", "j2"]),
    )
    template = env.get_template("run.html.j2")
    return template.render(
        run=run,
        book=book,
        tree_strategy=tree_strategy,
        steps=run.steps or {},
        doc_nodes=nodes,
        spheres=sorted(gv.spheres.values(), key=lambda x: x.book_order),
        sphere_name_by_id=sphere_name_by_id,
        rejected_units=rejected_units,
        rejected_edges=rejected_edges,
        cycle_events=cycle_events,
        assocs=assocs,
        cost_rows=sorted(cost_by_step.values(), key=lambda r: str(r["step"])),
        total_cost=data.cost_usd,
        cache_rate=cache_rate,
        total_calls=total_calls,
        graph_json=graph_json,
        entities=data.entities,
    )


SPARSE_REJECTED_SHARE = 0.3


def _serialize_entities(summary: dict[str, object] | None) -> dict[str, object] | None:
    if summary is None:
        return None
    top = summary["top"]
    assert isinstance(top, list)
    return {
        **summary,
        "top": [{"name": e.name, "kind": e.kind, "n_units": e.n_units} for e in top],
    }


def compute_report_data(
    session: Session, run_id: UUID, *, gv: GraphView | None = None
) -> ReportData:
    """Числа звіту обробки з бази (без HTML); означення полів — у докстрінгах `al.views`."""
    if session.get(PipelineRun, run_id) is None:
        raise KeyError(f"Запуск {run_id} не знайдено")
    gv = gv if gv is not None else load_graph(session, run_id)

    nodes = (
        session.execute(select(DocNode).where(DocNode.run_id == run_id).order_by(DocNode.ordinal))
        .scalars()
        .all()
    )
    by_id = {n.id: n for n in nodes}
    n_chunks = session.scalar(select(func.count()).select_from(Chunk).where(Chunk.run_id == run_id))
    n_merged = session.scalar(
        select(func.count()).where(Sphere.run_id == run_id, Sphere.merged_into.is_not(None))
    )
    units_rejected = int(
        session.scalar(select(func.count()).where(Unit.run_id == run_id, Unit.status == "rejected"))
        or 0
    )
    prereq_rejected = int(
        session.scalar(
            select(func.count()).where(
                SphereEdge.run_id == run_id,
                SphereEdge.type == "prerequisite",
                SphereEdge.status == "rejected",
            )
        )
        or 0
    )
    spheres = list(gv.spheres.values())
    n_units = sum(s.unit_count for s in spheres)
    n_prereq = gv.prereq.number_of_edges()

    unit_types: dict[str, int] = {}
    for s in spheres:
        for u in s.units:
            unit_types[u.type] = unit_types.get(u.type, 0) + 1

    def section_of(node_id: UUID | None) -> UUID | None:
        n = by_id.get(node_id) if node_id else None
        while n is not None and n.level > 1 and n.parent_id is not None:
            n = by_id.get(n.parent_id)
        return n.id if n is not None and n.level == 1 else None

    sphere_section = {s.id: section_of(s.doc_node_id) for s in spheres}
    rows: list[SectionRow] = []
    warnings: list[str] = []
    for n in (n for n in nodes if n.level == 1):
        ids = {sid for sid, sec in sphere_section.items() if sec == n.id}
        units = sum(gv.spheres[i].unit_count for i in ids)
        links = sum(1 for u, v in gv.prereq.edges() if u in ids or v in ids)
        pages = max(n.page_end - n.page_start + 1, 1)
        rows.append(
            SectionRow(
                node_id=n.id,
                title=n.title,
                spheres=len(ids),
                units=units,
                units_per_10_pages=units / pages * 10,
                links=links,
            )
        )
        # Службові розділи (передмова, подяки, відповіді…) порожні за задумом — не попередження.
        if not ids and not is_service_title(n.title):
            warnings.append(f"Розділ «{n.title}» не має жодної теми.")

    thin = sorted((s for s in spheres if s.unit_count == 0), key=lambda s: s.book_order)
    if thin:
        names = ", ".join(f"«{s.name}»" for s in thin[:5]) + ("…" if len(thin) > 5 else "")
        warnings.append(f"Тем без одиниць знання: {len(thin)} ({names}).")
    total_units = n_units + units_rejected
    if total_units and units_rejected / total_units > SPARSE_REJECTED_SHARE:
        warnings.append(
            f"Відкинуто {units_rejected} з {total_units} одиниць знання"
            f" ({units_rejected / total_units:.0%}) — понад {SPARSE_REJECTED_SHARE:.0%}."
        )

    cost = session.scalar(
        select(func.coalesce(func.sum(LlmCall.cost_usd), 0.0)).where(LlmCall.run_id == run_id)
    )
    return ReportData(
        funnel=Funnel(
            pages=max((n.page_end for n in nodes), default=0),
            chunks=int(n_chunks or 0),
            spheres=len(spheres),
            spheres_merged=int(n_merged or 0),
            units=n_units,
            units_rejected=units_rejected,
            prerequisites=n_prereq,
            prerequisite_candidates=n_prereq + prereq_rejected,
        ),
        by_section=rows,
        unit_types=unit_types,
        cost_usd=float(cost or 0.0),
        entities=_serialize_entities(entities_summary(session, run_id)),
        warnings=warnings,
    )
