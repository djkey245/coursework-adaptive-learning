"""Крок validate: розрив циклів DAG за мінімальним p, перевірка висячих сфер."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

import networkx as nx
from sqlalchemy import select

from al.db.models import Sphere, SphereEdge, Unit

if TYPE_CHECKING:
    from al.pipeline import StepContext


def run_validate(ctx: StepContext) -> dict[str, object]:
    """Гарантує ациклічність графа передумов і фіксує висячі сфери."""
    spheres = (
        ctx.session.execute(
            select(Sphere).where(
                Sphere.run_id == ctx.run.id,
                Sphere.merged_into.is_(None),
                Sphere.status != "rejected",
            )
        )
        .scalars()
        .all()
    )
    sphere_names = {s.id: s.name for s in spheres}

    edges = (
        ctx.session.execute(
            select(SphereEdge).where(
                SphereEdge.run_id == ctx.run.id,
                SphereEdge.type == "prerequisite",
                SphereEdge.status.in_(("proposed", "approved")),
            )
        )
        .scalars()
        .all()
    )

    g = nx.DiGraph()
    for sid in sphere_names:
        g.add_node(sid)

    edge_map: dict[tuple[uuid.UUID, uuid.UUID], SphereEdge] = {}
    for e in edges:
        if e.src_id in sphere_names and e.dst_id in sphere_names:
            g.add_edge(e.src_id, e.dst_id)
            edge_map[(e.src_id, e.dst_id)] = e

    cycles_broken = 0
    while True:
        try:
            cycle_edges = nx.find_cycle(g, orientation="original")
        except nx.NetworkXNoCycle:
            break

        # cycle_edges має вигляд [(u, v, 'forward'), ...]
        pairs = [(u, v) for u, v, _dir in cycle_edges]
        weakest_pair = min(
            pairs,
            key=lambda pair: (
                edge_map[pair].p if edge_map[pair].p is not None else 0.0,
                str(pair[0]),
                str(pair[1]),
            ),
        )
        weakest_edge = edge_map[weakest_pair]
        weakest_edge.status = "rejected"
        weakest_edge.status_reason = "cycle_break"
        g.remove_edge(*weakest_pair)
        cycles_broken += 1

        cycle_nodes = [sphere_names[u] for u, _v in pairs]
        ctx.event(
            "cycle_broken",
            {
                "cycle": cycle_nodes,
                "removed": {
                    "src": str(weakest_pair[0]),
                    "dst": str(weakest_pair[1]),
                    "p": weakest_edge.p,
                },
            },
        )

    non_rejected_units = (
        ctx.session.execute(
            select(Unit.sphere_id).where(Unit.run_id == ctx.run.id, Unit.status != "rejected")
        )
        .scalars()
        .all()
    )
    spheres_with_units = set(non_rejected_units)
    for s in spheres:
        if s.id not in spheres_with_units:
            ctx.event("dangling", {"sphere_id": str(s.id), "name": s.name})

    reduced = nx.transitive_reduction(g)
    transitive_hidden = g.number_of_edges() - reduced.number_of_edges()

    return {
        "spheres": len(spheres),
        "edges": g.number_of_edges(),
        "cycles_broken": cycles_broken,
        "transitive_hidden": transitive_hidden,
    }
