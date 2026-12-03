"""Порівняння верифікаторів (decision-1 проти генеративної моделі): F1, ECE, вартість."""

from __future__ import annotations

from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from al.db.models import LlmCall, PipelineRun, Sphere, SphereEdge, Unit, ValidationEvent
from al.llm.base import CallMeta, Clients
from al.llm.fallback import SelfReportedDecision


class VerifierRow(BaseModel):
    name: str
    model: str
    f1: float
    ece: float
    cost_usd: float
    threshold: float


class CompareReport(BaseModel):
    rows: list[VerifierRow]


def compute_ece(probs: list[float], labels: list[int], n_bins: int = 10) -> float:
    """Обчислює Expected Calibration Error у 10 рівномірних бінах."""
    n = len(probs)
    if n == 0:
        return 0.0
    ece = 0.0
    for b in range(n_bins):
        lo = b / n_bins
        hi = (b + 1) / n_bins
        indices = [
            i for i, p in enumerate(probs) if (lo <= p <= hi if b == n_bins - 1 else lo <= p < hi)
        ]
        if not indices:
            continue
        avg_conf = sum(probs[i] for i in indices) / len(indices)
        avg_acc = sum(labels[i] for i in indices) / len(indices)
        ece += (len(indices) / n) * abs(avg_acc - avg_conf)
    return ece


def _f1_at_threshold(probs: list[float], labels: list[int], threshold: float) -> float:
    tp = sum(1 for p, y in zip(probs, labels, strict=True) if p >= threshold and y == 1)
    fp = sum(1 for p, y in zip(probs, labels, strict=True) if p >= threshold and y == 0)
    fn = sum(1 for p, y in zip(probs, labels, strict=True) if p < threshold and y == 1)
    if tp == 0:
        return 0.0
    prec = tp / (tp + fp)
    rec = tp / (tp + fn)
    return 2 * prec * rec / (prec + rec)


def compare_verifiers(
    session: Session,
    gold_run_id: UUID,
    clients: Clients,
    generative_model: str,
    *,
    decision_model: str = "gemini-decision-1",
    threshold: float = 0.6,
) -> CompareReport:
    """Порівнює decision-1 і SelfReportedDecision на кандидатах ребер вихідного запуску."""
    gold_run = session.get(PipelineRun, gold_run_id)
    if gold_run is None:
        raise KeyError(f"Еталонний запуск {gold_run_id} не знайдено")
    src_run_id = gold_run.gold_of_run_id or gold_run.id

    gold_map_ev = (
        session.execute(
            select(ValidationEvent).where(
                ValidationEvent.run_id == gold_run_id,
                ValidationEvent.kind == "gold_map",
            )
        )
        .scalars()
        .first()
    )
    sphere_map: dict[UUID, UUID] = {}
    if gold_map_ev is not None:
        for k, v in gold_map_ev.payload.get("spheres", {}).items():
            sphere_map[UUID(k)] = UUID(v)

    gold_active_edges = {
        (e.src_id, e.dst_id)
        for e in session.execute(
            select(SphereEdge).where(
                SphereEdge.run_id == gold_run_id,
                SphereEdge.type == "prerequisite",
                SphereEdge.status != "rejected",
            )
        )
        .scalars()
        .all()
    }

    cand_edges = (
        session.execute(
            select(SphereEdge)
            .where(SphereEdge.run_id == src_run_id, SphereEdge.type == "prerequisite")
            .order_by(SphereEdge.created_at, SphereEdge.id)
        )
        .scalars()
        .all()
    )
    if not cand_edges:
        return CompareReport(
            rows=[
                VerifierRow(
                    name="decision",
                    model=decision_model,
                    f1=0.0,
                    ece=0.0,
                    cost_usd=0.0,
                    threshold=threshold,
                ),
                VerifierRow(
                    name="generative",
                    model=generative_model,
                    f1=0.0,
                    ece=0.0,
                    cost_usd=0.0,
                    threshold=threshold,
                ),
            ]
        )

    spheres = {
        s.id: s
        for s in session.execute(select(Sphere).where(Sphere.run_id == src_run_id)).scalars().all()
    }
    units = session.execute(select(Unit).where(Unit.run_id == src_run_id)).scalars().all()
    quote_by_sp: dict[UUID, str] = {}
    for u in units:
        quote_by_sp.setdefault(u.sphere_id, u.quote)

    by_dst: dict[UUID, list[SphereEdge]] = {}
    for e in cand_edges:
        by_dst.setdefault(e.dst_id, []).append(e)

    labels: list[int] = []
    dec_probs: list[float] = []
    gen_probs: list[float] = []
    fallback_dec = SelfReportedDecision(clients.gen, default_model=generative_model)

    dec_meta = CallMeta(step="compare_verifiers", role="compare_decision")
    gen_meta = CallMeta(step="compare_verifiers", role="compare_generative")

    for dst_id, edges_for_dst in by_dst.items():
        dst = spheres[dst_id]
        lines = [
            f"Цільова сфера (B): «{dst.name}» — {dst.description} (Цитата: {quote_by_sp.get(dst_id, '')})",
            "Кандидати (A):",
        ]
        questions: list[str] = []
        for e in edges_for_dst:
            src = spheres[e.src_id]
            lines.append(
                f"- «{src.name}» — {src.description} (Цитата: {quote_by_sp.get(e.src_id, '')})"
            )
            questions.append(f"Чи потрібно знати «{src.name}», щоб зрозуміти «{dst.name}»?")
            g_src = sphere_map.get(e.src_id, e.src_id)
            g_dst = sphere_map.get(e.dst_id, e.dst_id)
            labels.append(1 if (g_src, g_dst) in gold_active_edges else 0)

        ctx_text = "\n".join(lines)
        d_res = clients.dec.yes_no(ctx_text, questions, model=decision_model, meta=dec_meta)
        g_res = fallback_dec.yes_no(ctx_text, questions, model=generative_model, meta=gen_meta)
        dec_probs.extend(float(a.p_yes) for a in d_res)
        gen_probs.extend(float(a.p_yes) for a in g_res)

    def _cost_for_role(role_name: str) -> float:
        rows = (
            session.execute(
                select(LlmCall.cost_usd).where(
                    LlmCall.step == "compare_verifiers", LlmCall.role == role_name
                )
            )
            .scalars()
            .all()
        )
        return float(sum(rows))

    return CompareReport(
        rows=[
            VerifierRow(
                name="decision",
                model=decision_model,
                f1=_f1_at_threshold(dec_probs, labels, threshold),
                ece=compute_ece(dec_probs, labels),
                cost_usd=_cost_for_role("compare_decision"),
                threshold=threshold,
            ),
            VerifierRow(
                name="generative",
                model=generative_model,
                f1=_f1_at_threshold(gen_probs, labels, threshold),
                ece=compute_ece(gen_probs, labels),
                cost_usd=_cost_for_role("compare_generative"),
                threshold=threshold,
            ),
        ]
    )
