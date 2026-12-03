"""Крок bind: ієрархічна прив'язка чанків до канонічних сфер."""

from __future__ import annotations

import math
import uuid
from typing import TYPE_CHECKING

from sqlalchemy import delete, select

from al.db.models import Chunk, DocNode, Sphere, SphereChunk, Unit
from al.llm.base import CallMeta
from al.parallel import pmap

if TYPE_CHECKING:
    from al.pipeline import StepContext

MAX_CHOICE_CANDIDATES = 254


def _cosine_sim(a: list[float] | None, b: list[float] | None) -> float:
    if a is None or b is None:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def _chapter_node_map(nodes: list[DocNode]) -> dict[uuid.UUID, uuid.UUID]:
    by_id = {n.id: n for n in nodes}
    result: dict[uuid.UUID, uuid.UUID] = {}
    for n in nodes:
        cur: DocNode | None = n
        while cur is not None and cur.level > 1 and cur.parent_id is not None:
            cur = by_id.get(cur.parent_id)
        result[n.id] = cur.id if cur is not None else n.id
    return result


def run_bind(ctx: StepContext) -> dict[str, object]:
    """Прив'язує чанки до сфер: докази з extract (rank=0) + choice по розділу."""
    step_cfg = ctx.config.steps["bind"]
    top_k = int(step_cfg.params.get("top_k", 2))
    p_min = float(step_cfg.params.get("p_min", 0.3))
    k_fallback = int(step_cfg.params.get("k_fallback", 20))
    # Чанки, вже прив'язані доказами з extract, повторно не класифікуємо.
    only_unbound = bool(step_cfg.params.get("only_unbound", False))

    ctx.session.execute(delete(SphereChunk).where(SphereChunk.run_id == ctx.run.id))
    ctx.session.flush()

    nodes = ctx.session.execute(select(DocNode).where(DocNode.run_id == ctx.run.id)).scalars().all()
    chapter_of = _chapter_node_map(list(nodes))

    chunks = (
        ctx.session.execute(select(Chunk).where(Chunk.run_id == ctx.run.id).order_by(Chunk.ordinal))
        .scalars()
        .all()
    )
    missing = sum(1 for ch in chunks if ch.embedding is None)
    if missing:
        # Без ембедингів fallback-прив'язка мовчки дала б схожість 0 — краще впасти.
        raise RuntimeError(f"bind: {missing} чанків без ембедингів; спершу крок chunk_embed")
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
    units = (
        ctx.session.execute(
            select(Unit).where(Unit.run_id == ctx.run.id, Unit.status != "rejected")
        )
        .scalars()
        .all()
    )

    chunk_ids_set = {c.id for c in chunks}
    sphere_ids_set = {s.id for s in spheres}
    inserted_pairs: set[tuple[uuid.UUID, uuid.UUID]] = set()
    extract_bindings = 0

    for u in units:
        if u.sphere_id not in sphere_ids_set:
            continue
        for cid in u.evidence_chunk_ids:
            if cid not in chunk_ids_set:
                continue
            pair = (u.sphere_id, cid)
            if pair in inserted_pairs:
                continue
            inserted_pairs.add(pair)
            extract_bindings += 1
            ctx.session.add(
                SphereChunk(
                    run_id=ctx.run.id,
                    sphere_id=u.sphere_id,
                    chunk_id=cid,
                    rank=0,
                    p=1.0,
                    origin="llm",
                    status="proposed",
                    model=None,
                    evidence_chunk_ids=[cid],
                )
            )

    bound_by_extract = {cid for _sid, cid in inserted_pairs}

    spheres_by_chapter: dict[uuid.UUID, list[Sphere]] = {}
    for s in spheres:
        if s.doc_node_id is not None:
            chap_id = chapter_of.get(s.doc_node_id, s.doc_node_id)
            spheres_by_chapter.setdefault(chap_id, []).append(s)

    choice_bindings = 0
    if spheres:
        meta = CallMeta(step="bind", role="binder", prompt=step_cfg.prompt)
        jobs: list[tuple[Chunk, list[Sphere]]] = []
        for ch in chunks:
            chap_id = chapter_of.get(ch.doc_node_id, ch.doc_node_id)
            candidates = list(spheres_by_chapter.get(chap_id, []))
            if not candidates:
                candidates = sorted(
                    spheres,
                    key=lambda s: _cosine_sim(ch.embedding, s.embedding),
                    reverse=True,
                )[:k_fallback]
            elif len(candidates) > MAX_CHOICE_CANDIDATES:
                candidates = sorted(
                    candidates,
                    key=lambda s: _cosine_sim(ch.embedding, s.embedding),
                    reverse=True,
                )[:MAX_CHOICE_CANDIDATES]
            if candidates and not (only_unbound and ch.id in bound_by_extract):
                jobs.append((ch, candidates))

        results = pmap(
            lambda job: ctx.clients.decision_for(step_cfg.model, step_cfg.thinking).choice(
                context=job[0].text,
                question="До якої сфери належить фрагмент?",
                options=[s.name for s in job[1]],
                model=step_cfg.model,
                meta=meta,
                allow_none=True,
            ),
            jobs,
            ctx.config.concurrency,
        )

        for (ch, candidates), res in zip(jobs, results, strict=True):
            scored = sorted(
                [
                    (candidates[i], res.probs[i])
                    for i in range(min(len(candidates), len(res.probs)))
                    if res.probs[i] >= p_min
                ],
                key=lambda item: item[1],
                reverse=True,
            )[:top_k]

            for rank_idx, (sp, prob) in enumerate(scored, start=1):
                pair = (sp.id, ch.id)
                if pair in inserted_pairs:
                    continue
                inserted_pairs.add(pair)
                choice_bindings += 1
                ctx.session.add(
                    SphereChunk(
                        run_id=ctx.run.id,
                        sphere_id=sp.id,
                        chunk_id=ch.id,
                        rank=rank_idx,
                        p=float(prob),
                        origin="llm",
                        status="proposed",
                        model=step_cfg.model,
                        evidence_chunk_ids=[ch.id],
                    )
                )

    return {
        "chunks": len(chunks),
        "extract_bindings": extract_bindings,
        "choice_bindings": choice_bindings,
    }
