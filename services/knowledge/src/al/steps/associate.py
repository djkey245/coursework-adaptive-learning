"""Крок associate: асоціативні ребра між сферами з різних розділів."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import delete, select

from al.db.models import AssocEdge, DocNode, Sphere, SphereEdge, Unit
from al.llm.base import CallMeta, Choice
from al.parallel import pmap
from al.steps.bind import _chapter_node_map
from al.vectors import cosine_matrix

if TYPE_CHECKING:
    from al.pipeline import StepContext

ASSOC_OPTIONS: tuple[tuple[str, str], ...] = (
    ("contrasts_with", "Протиставлення: сфери контрастують або описують протилежні явища"),
    ("analogous_to", "Аналогія: подібні явища чи механізми в різних контекстах"),
    ("causes", "Причина і наслідок: одне явище зумовлює або спричиняє інше"),
    ("related_to", "Тематичний зв'язок: сфери суттєво пов'язані без прямої передумови"),
)


def run_associate(ctx: StepContext) -> dict[str, object]:
    """Будує асоціативні ребра між сферами різних розділів рівня 1."""
    step_cfg = ctx.config.steps["associate"]
    top_k = int(step_cfg.params.get("k", 5))
    p_threshold = float(step_cfg.params.get("p_threshold", 0.5))

    ctx.session.execute(delete(AssocEdge).where(AssocEdge.run_id == ctx.run.id))
    ctx.session.flush()

    nodes = ctx.session.execute(select(DocNode).where(DocNode.run_id == ctx.run.id)).scalars().all()
    chapter_of = _chapter_node_map(list(nodes))

    spheres = (
        ctx.session.execute(
            select(Sphere)
            .where(
                Sphere.run_id == ctx.run.id,
                Sphere.merged_into.is_(None),
                Sphere.status != "rejected",
            )
            .order_by(Sphere.book_order)
        )
        .scalars()
        .all()
    )
    if len(spheres) < 2:
        return {"pairs_checked": 0, "assoc_edges": 0}

    prereq_edges = (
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
    prereq_pairs: set[tuple[uuid.UUID, uuid.UUID]] = set()
    for e in prereq_edges:
        prereq_pairs.add((e.src_id, e.dst_id))
        prereq_pairs.add((e.dst_id, e.src_id))

    units = (
        ctx.session.execute(
            select(Unit).where(Unit.run_id == ctx.run.id, Unit.status != "rejected")
        )
        .scalars()
        .all()
    )
    quote_by_sphere: dict[uuid.UUID, str] = {}
    for u in units:
        if u.sphere_id not in quote_by_sphere:
            quote_by_sphere[u.sphere_id] = u.quote

    chap_by_sphere: dict[uuid.UUID, uuid.UUID | None] = {
        s.id: (chapter_of.get(s.doc_node_id, s.doc_node_id) if s.doc_node_id else None)
        for s in spheres
    }
    sphere_by_id = {s.id: s for s in spheres}

    seen_pairs: set[tuple[uuid.UUID, uuid.UUID]] = set()
    candidate_pairs: list[tuple[Sphere, Sphere]] = []
    sims = cosine_matrix([s.embedding for s in spheres])
    for i, s in enumerate(spheres):
        others_idx = [
            j
            for j, o in enumerate(spheres)
            if o.id != s.id
            and chap_by_sphere[o.id] != chap_by_sphere[s.id]
            and (s.id, o.id) not in prereq_pairs
        ]
        others_idx.sort(key=lambda j: float(sims[i, j]), reverse=True)
        others = [spheres[j] for j in others_idx]
        for o in others[:top_k]:
            key = (min(s.id, o.id), max(s.id, o.id))
            if key in seen_pairs:
                continue
            seen_pairs.add(key)
            candidate_pairs.append((sphere_by_id[key[0]], sphere_by_id[key[1]]))

    option_labels = [desc for _t, desc in ASSOC_OPTIONS]
    meta = CallMeta(step="associate", role="associator", prompt=step_cfg.prompt)
    created = 0

    def _ask(pair: tuple[Sphere, Sphere]) -> Choice:
        a, b = pair
        context = (
            f"Сфера A: «{a.name}» — {a.description} (Цитата: {quote_by_sphere.get(a.id, '')})\n"
            f"Сфера B: «{b.name}» — {b.description} (Цитата: {quote_by_sphere.get(b.id, '')})"
        )
        question = f"Який асоціативний зв'язок поєднує «{a.name}» і «{b.name}»?"
        return ctx.clients.decision_for(step_cfg.model, step_cfg.thinking).choice(
            context=context,
            question=question,
            options=option_labels,
            model=step_cfg.model,
            meta=meta,
            allow_none=True,
        )

    results = pmap(_ask, candidate_pairs, ctx.config.concurrency)

    for (a, b), res in zip(candidate_pairs, results, strict=True):
        if res.index is None or res.index >= len(ASSOC_OPTIONS):
            continue
        prob = res.probs[res.index] if res.index < len(res.probs) else 0.0
        if prob < p_threshold:
            continue
        edge_type = ASSOC_OPTIONS[res.index][0]
        created += 1
        ctx.session.add(
            AssocEdge(
                run_id=ctx.run.id,
                src_id=a.id,
                dst_id=b.id,
                type=edge_type,
                p=float(prob),
                origin="llm",
                status="proposed",
                model=step_cfg.model,
            )
        )

    return {"pairs_checked": len(candidate_pairs), "assoc_edges": created}
