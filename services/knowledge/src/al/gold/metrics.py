"""Розрахунок P/R/F1 для сфер, ОЗ та ребер передумов."""

from __future__ import annotations

from difflib import SequenceMatcher
from uuid import UUID

from pydantic import BaseModel

from al.gold.match import Matching
from al.graph import GraphView


class PRF(BaseModel):
    precision: float
    recall: float
    f1: float
    tp: int
    fp: int
    fn: int


class EvalReport(BaseModel):
    spheres: PRF
    units: PRF
    prerequisites: PRF
    ambiguous: list[tuple[UUID, list[UUID]]]


def compute_prf(tp: int, pred_total: int, gold_total: int) -> PRF:
    fp = max(0, pred_total - tp)
    fn = max(0, gold_total - tp)
    precision = tp / pred_total if pred_total > 0 else (1.0 if gold_total == 0 else 0.0)
    recall = tp / gold_total if gold_total > 0 else (1.0 if pred_total == 0 else 0.0)
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    return PRF(precision=precision, recall=recall, f1=f1, tp=tp, fp=fp, fn=fn)


def _norm(s: str) -> str:
    return " ".join(s.lower().split())


def evaluate(pred: GraphView, gold: GraphView, matching: Matching) -> EvalReport:
    """Рахує P/R/F1 на трьох рівнях: сфери, ОЗ і передумови."""
    # 1. Сфери
    tp_spheres = len(matching.pairs)
    spheres_prf = compute_prf(tp_spheres, len(pred.spheres), len(gold.spheres))

    # 2. ОЗ (у межах зіставлених сфер)
    pred_unit_total = sum(len(s.units) for s in pred.spheres.values())
    gold_unit_total = sum(len(s.units) for s in gold.spheres.values())
    tp_units = 0
    for pid, gid in matching.pairs.items():
        p_units = pred.spheres[pid].units
        g_units = gold.spheres[gid].units
        used_g: set[int] = set()
        for pu in p_units:
            best_idx: int | None = None
            best_score = 0.0
            for gi, gu in enumerate(g_units):
                if gi in used_g:
                    continue
                sim = SequenceMatcher(None, _norm(pu.text), _norm(gu.text)).ratio()
                if pu.chunk_id is not None and gu.chunk_id == pu.chunk_id:
                    sim = min(1.0, sim + 0.1)
                if sim >= 0.8 and sim > best_score:
                    best_score = sim
                    best_idx = gi
            if best_idx is not None:
                used_g.add(best_idx)
                tp_units += 1
    units_prf = compute_prf(tp_units, pred_unit_total, gold_unit_total)

    # 3. Ребра передумов
    gold_edges = set(gold.prereq.edges())
    tp_edges = 0
    for u, v in pred.prereq.edges():
        if u in matching.pairs and v in matching.pairs:
            if (matching.pairs[u], matching.pairs[v]) in gold_edges:
                tp_edges += 1
    edges_prf = compute_prf(
        tp_edges,
        pred.prereq.number_of_edges(),
        gold.prereq.number_of_edges(),
    )

    return EvalReport(
        spheres=spheres_prf,
        units=units_prf,
        prerequisites=edges_prf,
        ambiguous=matching.ambiguous,
    )
