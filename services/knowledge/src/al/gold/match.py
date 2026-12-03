"""Зіставлення сфер між двома запусками (gold_map -> назва -> ембединг)."""

from __future__ import annotations

import math
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from al.db.models import ValidationEvent
from al.graph import GraphView
from al.llm.base import CallMeta, EmbeddingClient


class Matching(BaseModel):
    pairs: dict[UUID, UUID] = Field(default_factory=dict)
    ambiguous: list[tuple[UUID, list[UUID]]] = Field(default_factory=list)


def _norm_name(name: str) -> str:
    return " ".join(name.lower().split())


def _cosine_sim(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def match_spheres(
    pred: GraphView,
    gold: GraphView,
    emb: EmbeddingClient | None = None,
    *,
    session: Session | None = None,
    pred_run_id: UUID | None = None,
    gold_run_id: UUID | None = None,
    embed_model: str = "gemini-embedding-2",
    sim_threshold: float = 0.85,
    margin: float = 0.05,
) -> Matching:
    """Зіставляє сфери pred -> gold через gold_map, нормалізовану назву або ембединг."""
    if session is not None and pred_run_id is not None and gold_run_id is not None:
        ev = (
            session.execute(
                select(ValidationEvent).where(
                    ValidationEvent.run_id == gold_run_id,
                    ValidationEvent.kind == "gold_map",
                )
            )
            .scalars()
            .first()
        )
        if ev is not None and ev.payload.get("source_run_id") == str(pred_run_id):
            raw_map: dict[str, str] = ev.payload.get("spheres", {})
            pairs: dict[UUID, UUID] = {}
            for p_str, g_str in raw_map.items():
                pid, gid = UUID(p_str), UUID(g_str)
                if pid in pred.spheres and gid in gold.spheres:
                    pairs[pid] = gid
            return Matching(pairs=pairs, ambiguous=[])

    pairs = {}
    ambiguous: list[tuple[UUID, list[UUID]]] = []

    gold_by_name: dict[str, list[UUID]] = {}
    for gid, gs in gold.spheres.items():
        gold_by_name.setdefault(_norm_name(gs.name), []).append(gid)

    matched_gold: set[UUID] = set()
    unmatched_pred: list[UUID] = []

    for pid, ps in pred.spheres.items():
        g_matches = [
            gid for gid in gold_by_name.get(_norm_name(ps.name), []) if gid not in matched_gold
        ]
        if len(g_matches) == 1:
            pairs[pid] = g_matches[0]
            matched_gold.add(g_matches[0])
        elif len(g_matches) > 1:
            ambiguous.append((pid, g_matches))
        else:
            unmatched_pred.append(pid)

    remaining_gold = [gid for gid in gold.spheres if gid not in matched_gold]
    if unmatched_pred and remaining_gold and emb is not None:
        meta = CallMeta(step="eval", role="sphere_matcher")
        pred_texts = [
            f"{pred.spheres[pid].name}. {pred.spheres[pid].description}" for pid in unmatched_pred
        ]
        gold_texts = [
            f"{gold.spheres[gid].name}. {gold.spheres[gid].description}" for gid in remaining_gold
        ]
        pred_vecs = emb.embed(pred_texts, task="query", model=embed_model, meta=meta)
        gold_vecs = emb.embed(gold_texts, task="document", model=embed_model, meta=meta)

        for pid, pvec in zip(unmatched_pred, pred_vecs, strict=True):
            scored = sorted(
                [
                    (gid, _cosine_sim(pvec, gvec))
                    for gid, gvec in zip(remaining_gold, gold_vecs, strict=True)
                ],
                key=lambda item: item[1],
                reverse=True,
            )
            if not scored or scored[0][1] < sim_threshold:
                continue
            top1_id, top1_sim = scored[0]
            if len(scored) == 1 or (top1_sim - scored[1][1]) >= margin:
                pairs[pid] = top1_id
                matched_gold.add(top1_id)
            else:
                close = [
                    gid for gid, sim in scored if sim >= sim_threshold and (top1_sim - sim) < margin
                ]
                ambiguous.append((pid, close))

    return Matching(pairs=pairs, ambiguous=ambiguous)
