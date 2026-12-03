"""Крок edges: кандидати (LLM + попередні в розділі + ембединги) -> верифікація."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from al.db.models import DocNode, Sphere, SphereEdge, Unit
from al.llm.base import CallMeta, YesNo
from al.parallel import pmap
from al.prompts.registry import render
from al.steps.bind import _chapter_node_map
from al.vectors import cosine_matrix

if TYPE_CHECKING:
    from al.pipeline import StepContext


class EdgeCandidateItem(BaseModel):
    sphere_id: str
    reason: str = ""
    evidence_chunk_id: str | None = None


class EdgeCandidatesOut(BaseModel):
    items: list[EdgeCandidateItem] = Field(default_factory=list)


class TargetCandidates(BaseModel):
    target_id: str
    items: list[EdgeCandidateItem] = Field(default_factory=list)


class BatchedEdgeCandidatesOut(BaseModel):
    targets: list[TargetCandidates] = Field(default_factory=list)


def _catalog_line(s: Sphere) -> str:
    return f"- {s.id} | {s.name}: {s.description}"


def _compact_catalog_line(s: Sphere) -> str:
    return f"- {s.id} | {s.name}"


def sphere_quotes(session: Session, run_id: uuid.UUID) -> dict[uuid.UUID, str]:
    """Цитата першої (за id) невідхиленої ОЗ кожної сфери — детерміновано між кроками."""
    rows = session.execute(
        select(Unit.sphere_id, Unit.quote)
        .where(Unit.run_id == run_id, Unit.status != "rejected")
        .order_by(Unit.sphere_id, Unit.id)
    ).all()
    quotes: dict[uuid.UUID, str] = {}
    for sphere_id, quote in rows:
        quotes.setdefault(sphere_id, quote)
    return quotes


# Без цієї преамбули decision-модель у наративних книгах (історія) приймає за
# передумову хронологію, причину чи сусідство: 35 хибних проти 2 з нею на 80 парах
# розмітки (експеримент 08); на Think Python точність 0.94 -> 1.00.
VERIFY_RULES = (
    "Ти оцінюєш зв'язки між темами навчальної книги для персонального шляху навчання.\n"
    "Передумова — це тема, без якої учень НЕ ЗРОЗУМІЄ іншу тему: бракуватиме понять, "
    "термінів чи навичок. Передумова — це НЕ:\n"
    "- те, що сталося раніше в часі чи стоїть раніше в книзі;\n"
    "- причина, контекст чи фон, якщо другу тему можна зрозуміти й без них;\n"
    "- ширша тема, що містить іншу (це відношення «частина — ціле»);\n"
    "- сусідня тема того ж розділу.\n"
)


def verify_context(target: Sphere, cands: list[Sphere], quotes: dict[uuid.UUID, str]) -> str:
    """Спільний контекст перевірки передумов цілі B і ваг encompasses."""
    lines = [
        VERIFY_RULES,
        f"Цільова сфера (B): «{target.name}» — {target.description}\n"
        f"Цитата: {quotes.get(target.id, '')}\n",
        "Кандидати-передумови (A):",
    ]
    for a in cands:
        lines.append(f"- «{a.name}» — {a.description} (Цитата: {quotes.get(a.id, '')})")
    return "\n".join(lines)


def run_edges(ctx: StepContext) -> dict[str, object]:
    """Будує ребра prerequisite за схемою кандидати -> верифікація (ваги — крок encompasses).

    Генератор кандидатів бачить не весь каталог книги, а `catalog_k` найближчих
    за ембедингом сфер разом із попередніми в тому ж розділі. Так вхід виклику
    не росте з розміром книги, а вартість кроку лінійна за кількістю сфер.
    """
    step_cfg = ctx.config.steps["edges"]
    params = step_cfg.params
    p_threshold = float(params.get("p_threshold", 0.6))
    k_llm = int(params.get("k_llm", 5))
    k_embed = int(params.get("k_embed", 5))
    k_prev = int(params.get("k_prev_in_chapter", 3))
    catalog_k = int(params.get("catalog_k", 40))
    cand_model = str(params.get("candidate_model", "gemini-3.5-flash-lite"))
    cand_prompt = str(params.get("candidate_prompt", "edge_candidates@v2"))
    cand_thinking = params.get("candidate_thinking")
    # Генератор кандидатів на LLM — найдорожча частина кроку. Без нього кандидати
    # дають лише детерміновані джерела (ембединги, попередні в розділі),
    # а decision-1 їх перевіряє.
    use_generator = bool(params.get("candidate_generator", True))
    workers = ctx.config.concurrency

    ctx.session.execute(delete(SphereEdge).where(SphereEdge.run_id == ctx.run.id))
    ctx.session.flush()

    nodes = ctx.session.execute(select(DocNode).where(DocNode.run_id == ctx.run.id)).scalars().all()
    chapter_of = _chapter_node_map(list(nodes))

    spheres = list(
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
        return {"prerequisite_proposed": 0, "prerequisite_rejected": 0}

    quote_by_sphere = sphere_quotes(ctx.session, ctx.run.id)

    sphere_by_id = {s.id: s for s in spheres}
    sims = cosine_matrix([s.embedding for s in spheres])
    chap = [
        chapter_of.get(s.doc_node_id, s.doc_node_id) if s.doc_node_id is not None else None
        for s in spheres
    ]

    cand_meta = CallMeta(step="edges", role="edge_candidate_generator", prompt=cand_prompt)
    verify_meta = CallMeta(step="edges", role="edge_verifier", prompt=step_cfg.prompt)

    # 1. Підготовка: каталог і детерміновані кандидати для кожної цільової сфери
    catalogs: list[list[Sphere]] = []
    det_cands: list[dict[uuid.UUID, set[str]]] = []
    for i, target in enumerate(spheres):
        others = [j for j in range(len(spheres)) if j != i]
        has_emb = target.embedding is not None
        if has_emb:
            by_sim = sorted(others, key=lambda j: float(sims[i, j]), reverse=True)
        else:
            by_sim = sorted(others, key=lambda j: abs(j - i))

        prev_in_chap = [
            j for j in reversed(range(i)) if chap[i] is not None and chap[j] == chap[i]
        ][:k_prev]

        catalog_idx = list(dict.fromkeys(by_sim[:catalog_k] + prev_in_chap))
        catalog_idx.sort()  # порядок книги
        catalogs.append([spheres[j] for j in catalog_idx])

        det: dict[uuid.UUID, set[str]] = {}
        for j in prev_in_chap:
            det.setdefault(spheres[j].id, set()).add("prev_in_chapter")
        if k_embed > 0 and has_emb:
            earlier = [j for j in by_sim if j < i and spheres[j].embedding is not None]
            for j in earlier[:k_embed]:
                det.setdefault(spheres[j].id, set()).add("embedding")
        det_cands.append(det)

    # 2. LLM-кандидати (батчем по кілька цільових сфер і через Batch API при mode=batch)
    if use_generator and k_llm > 0 and spheres:
        cand_batch_size = max(1, int(params.get("candidate_batch_size", 15)))
        cand_batch_prompt = str(params.get("candidate_batch_prompt", "edge_candidates_batch@v1"))
        wait_batch = getattr(ctx, "wait_batch", True)
        pending_job = getattr(ctx, "pending_batch_job", None)

        if cand_batch_size == 1:
            prompts = [
                render(
                    cand_prompt,
                    k_llm=k_llm,
                    target_id=str(spheres[i].id),
                    target_name=spheres[i].name,
                    target_description=spheres[i].description,
                    catalog="\n".join(_catalog_line(s) for s in catalogs[i]),
                )
                for i in range(len(spheres))
            ]
            if step_cfg.mode == "batch":
                llm_outs = ctx.clients.gen.generate_batch(
                    prompts,
                    EdgeCandidatesOut,
                    model=cand_model,
                    meta=cand_meta,
                    thinking=cand_thinking,
                    job_name=pending_job,
                    wait=wait_batch,
                )
            else:
                llm_outs = pmap(
                    lambda p: ctx.clients.gen.generate(
                        p,
                        EdgeCandidatesOut,
                        model=cand_model,
                        meta=cand_meta,
                        thinking=cand_thinking,
                    ),
                    prompts,
                    workers,
                    on_done=ctx.progress_counter(len(prompts)),
                )
        else:
            batch_groups = [
                list(range(start, min(start + cand_batch_size, len(spheres))))
                for start in range(0, len(spheres), cand_batch_size)
            ]
            batch_prompts: list[str] = []
            for idxs in batch_groups:
                union_map: dict[uuid.UUID, Sphere] = {}
                for idx in idxs:
                    for s in catalogs[idx]:
                        union_map.setdefault(s.id, s)
                union_sorted = sorted(union_map.values(), key=lambda s: s.book_order)
                targets_block = "\n".join(
                    f"- {spheres[idx].id} | {spheres[idx].name}: {spheres[idx].description}"
                    for idx in idxs
                )
                catalog_block = "\n".join(_compact_catalog_line(s) for s in union_sorted)
                batch_prompts.append(
                    render(
                        cand_batch_prompt,
                        k_llm=k_llm,
                        targets=targets_block,
                        catalog=catalog_block,
                    )
                )
            batch_meta = CallMeta(
                step="edges",
                role="edge_candidate_generator",
                prompt=cand_batch_prompt,
            )
            if step_cfg.mode == "batch":
                batch_outs = ctx.clients.gen.generate_batch(
                    batch_prompts,
                    BatchedEdgeCandidatesOut,
                    model=cand_model,
                    meta=batch_meta,
                    thinking=cand_thinking,
                    job_name=pending_job,
                    wait=wait_batch,
                )
            else:
                batch_outs = pmap(
                    lambda p: ctx.clients.gen.generate(
                        p,
                        BatchedEdgeCandidatesOut,
                        model=cand_model,
                        meta=batch_meta,
                        thinking=cand_thinking,
                    ),
                    batch_prompts,
                    workers,
                )
            by_target: dict[str, EdgeCandidatesOut] = {}
            for bout in batch_outs:
                for tc in bout.targets:
                    by_target[tc.target_id] = EdgeCandidatesOut(items=tc.items)
            llm_outs = [by_target.get(str(s.id), EdgeCandidatesOut()) for s in spheres]
    else:
        llm_outs = [EdgeCandidatesOut() for _ in spheres]

    # 3. Об'єднання кандидатів (головний потік: події пишуться в сесію)
    jobs: list[tuple[Sphere, list[Sphere], dict[uuid.UUID, set[str]], dict, str]] = []
    for i, (target, out) in enumerate(zip(spheres, llm_outs, strict=True)):
        catalog_ids = {s.id for s in catalogs[i]}
        sources_by_cand: dict[uuid.UUID, set[str]] = {}
        evidence_by_cand: dict[uuid.UUID, list[uuid.UUID]] = {}
        valid_llm_added = 0
        for item in out.items:
            if valid_llm_added >= k_llm:
                break
            try:
                cid = uuid.UUID(str(item.sphere_id))
            except ValueError:
                cid = None
            if cid is None or cid not in catalog_ids:
                ctx.event(
                    "unknown_candidate",
                    {"target_id": str(target.id), "candidate_id": item.sphere_id},
                )
                continue
            if cid == target.id:
                continue
            sources_by_cand.setdefault(cid, set()).add("llm")
            if item.evidence_chunk_id:
                try:
                    evidence_by_cand.setdefault(cid, []).append(
                        uuid.UUID(str(item.evidence_chunk_id))
                    )
                except ValueError:
                    pass
            valid_llm_added += 1
        for cid, srcs in det_cands[i].items():
            sources_by_cand.setdefault(cid, set()).update(srcs)

        # Порядок книги: детермінований контекст перевірки.
        cand_list = sorted(
            (sphere_by_id[cid] for cid in sources_by_cand), key=lambda a: a.book_order
        )
        if not cand_list:
            continue
        jobs.append(
            (
                target,
                cand_list,
                sources_by_cand,
                evidence_by_cand,
                verify_context(target, cand_list, quote_by_sphere),
            )
        )

    # 4. Верифікація паралельно: один запит на B. У тому ж запиті — ваги encompasses
    # («практика B тренує A») для всіх кандидатів: контекст спільний, тож вхід
    # рахується один раз. Вага — імовірність «так»: питання так/ні коштує ≈46 токенів
    # проти ≈117 у score, а порядок ваг майже той самий (Spearman 0.81, експеримент 05).
    # Зберігаємо вагу лише для прийнятих передумов.
    def _verify(job: tuple[Any, ...]) -> tuple[list[YesNo], list[YesNo]]:
        target, cands = job[0], job[1]
        prereq_q = [f"Чи потрібно знати «{a.name}», щоб зрозуміти «{target.name}»?" for a in cands]
        enc_q = [f"Чи тренує практика «{target.name}» також «{a.name}»?" for a in cands]
        res = ctx.clients.decision_for(step_cfg.model, step_cfg.thinking).yes_no(
            job[4], prereq_q + enc_q, model=step_cfg.model, meta=verify_meta
        )
        return res[: len(cands)], res[len(cands) :]

    answers = pmap(_verify, jobs, workers, on_done=ctx.progress_counter(len(jobs)))

    prereq_proposed = 0
    prereq_rejected = 0
    encompasses = 0
    for (target, cand_list, sources_by_cand, evidence_by_cand, _ctx), (
        yn_results,
        enc_results,
    ) in zip(jobs, answers, strict=True):
        for a, yn, enc in zip(cand_list, yn_results, enc_results, strict=True):
            accepted = yn.p_yes >= p_threshold
            if accepted:
                prereq_proposed += 1
            else:
                prereq_rejected += 1
            ctx.session.add(
                SphereEdge(
                    run_id=ctx.run.id,
                    src_id=a.id,
                    dst_id=target.id,
                    type="prerequisite",
                    p=float(yn.p_yes),
                    origin="llm",
                    status="proposed" if accepted else "rejected",
                    status_reason=None if accepted else "below_threshold",
                    model=step_cfg.model,
                    candidate_source=sorted(sources_by_cand[a.id]),
                    evidence_chunk_ids=evidence_by_cand.get(a.id, []),
                )
            )
            if accepted:
                encompasses += 1
                ctx.session.add(
                    SphereEdge(
                        run_id=ctx.run.id,
                        src_id=target.id,
                        dst_id=a.id,
                        type="encompasses",
                        weight=float(enc.p_yes),
                        p=float(enc.p_yes),
                        origin="llm",
                        status="proposed",
                        model=step_cfg.model,
                        candidate_source=sorted(sources_by_cand[a.id]),
                    )
                )

    return {
        "prerequisite_proposed": prereq_proposed,
        "prerequisite_rejected": prereq_rejected,
        "encompasses": encompasses,
        "catalog_k": catalog_k,
        "candidate_generator": use_generator,
    }
