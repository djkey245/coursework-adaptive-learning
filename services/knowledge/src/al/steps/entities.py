"""Крок entities: злиття згадок у сутності книги й `precedes` між фактами за датами.

Іде після `ground` і працює лише з невідхиленими ОЗ (ADR-0010, ADR-0011). Згадки
виділяє сам крок: один виклик light-моделі на вікно екстракції (`entities@v2`), поверхню
кожної згадки перевіряє дослівно за текстом ОЗ. Далі групує згадки в сутності, зливає
аліаси (особи — детерміновано, решта — питанням decision-моделі `params.merge_model`),
позначає надто загальні сутності й ставить хронологічні зв'язки між фактами спільної сутності.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import delete

from al.db.models import BookEntity, UnitEntity, UnitLink
from al.llm.base import BatchPendingError, CallMeta
from al.parallel import pmap
from al.prompts.registry import render
from al.relations.dates import chronology_chain, extract_date
from al.relations.entities import (
    Mention,
    MentionsOut,
    apply_merges,
    collect_mentions,
    group_mentions,
    mark_generic,
    merge_roots,
    norm_text,
    units_block,
    windows_of,
)
from al.relations.merge import (
    MERGE_PROMPT,
    merge_candidates,
    merge_context,
    merge_question,
    person_merges,
)
from al.relations.units import load_units

if TYPE_CHECKING:
    from al.pipeline import StepContext

EMBED_BATCH_SIZE = 100


def run_entities(ctx: StepContext) -> dict[str, object]:
    """Виділяє згадки в ОЗ, будує сутності книги й зв'язки `precedes` за датами."""
    step_cfg = ctx.config.steps.get("entities")
    # Старі конфіги без розділу `entities` (або вимкнений крок) — нічого не змінюємо.
    if step_cfg is None or not bool(step_cfg.params.get("enabled", True)):
        return {"skipped": True}
    params = step_cfg.params
    max_share = float(params.get("max_share", 0.05))
    embed_model = str(params.get("embed_model", "gemini-embedding-2"))
    min_cos = float(params.get("min_cos", 0.85))
    top = int(params.get("top", 3))
    p_threshold = float(params.get("p_threshold", 0.6))
    context_units = int(params.get("context_units", 3))
    merge_model = str(params.get("merge_model", "gemini-decision-1"))
    chunk_cfg = ctx.config.steps["chunk_index"]
    dim = int(params.get("dim", chunk_cfg.params.get("dim", 1536)))

    run_id = ctx.run.id
    session = ctx.session

    # Ідемпотентність: прибираємо результати попереднього запуску кроку, зокрема самі згадки.
    session.execute(delete(UnitEntity).where(UnitEntity.run_id == run_id))
    # Лише власні зв'язки кроку: таблиця розрахована й на інші типи та джерела.
    session.execute(delete(UnitLink).where(UnitLink.run_id == run_id, UnitLink.source == "dates"))
    session.execute(delete(BookEntity).where(BookEntity.run_id == run_id))

    units = load_units(session, run_id, ctx.config)
    units_by_id = {u.id: u for u in units}

    # Витяг згадок: один виклик на вікно екстракції.
    wins = windows_of(units)
    prompt_ref = step_cfg.prompt or "entities@v2"
    language = ctx.book.language or "uk"
    prompts = [render(prompt_ref, language=language, units=units_block(w)) for w in wins]
    meta = CallMeta(step="entities", role="entity_extractor", prompt=prompt_ref)
    outs: list[Any] = []
    if prompts:
        if step_cfg.mode == "batch":
            try:
                outs = ctx.clients.gen.generate_batch(
                    prompts,
                    MentionsOut,
                    model=step_cfg.model,
                    meta=meta,
                    thinking=step_cfg.thinking,
                    job_name=getattr(ctx, "pending_batch_job", None),
                    wait=getattr(ctx, "wait_batch", True),
                )
            except BatchPendingError as exc:
                exc.phase = "generate"
                raise
        else:
            outs = pmap(
                lambda prompt: ctx.clients.gen.generate(
                    prompt,
                    MentionsOut,
                    model=step_cfg.model,
                    meta=meta,
                    thinking=step_cfg.thinking,
                ),
                prompts,
                ctx.config.concurrency,
                on_done=ctx.progress_counter(len(prompts)),
            )

    # Порядок згадок — за книгою, тож id сутностей (і питання злиття) стабільні між запусками.
    found: dict[uuid.UUID, list[Mention]] = {}
    used_rows: list[UnitEntity] = []
    n_rejected = 0
    for win, out in zip(wins, outs, strict=True):
        accepted, rejected = collect_mentions(win, out)
        for rej in rejected:
            n_rejected += 1
            n = int(rej["unit"])  # type: ignore[call-overload]
            in_window = 1 <= n <= len(win)
            payload: dict[str, Any] = {
                "unit_id": str(win[n - 1].id) if in_window else None,
                "surface": rej["surface"],
                "reason": rej["reason"],
            }
            if not in_window:
                payload["unit"] = n
            ctx.event("entity_mention_rejected", payload)
        for u in win:
            mentions = accepted.get(u.id)
            if not mentions:
                continue
            mentions = sorted(mentions, key=lambda m: (m.kind, norm_text(m.name), m.surface))
            found[u.id] = mentions
            for m in mentions:
                row = UnitEntity(
                    run_id=run_id, unit_id=u.id, name=m.name, kind=m.kind, surface=m.surface
                )
                session.add(row)
                used_rows.append(row)
    session.flush()

    ents = group_mentions(found)
    by_id = {e.id: e for e in ents}

    candidates: list[tuple[int, int]] = []
    # Особи не йдуть на decision (ADR-0010), тож їхні назви не ембедимо; вектори
    # вирівняні з `non_person`, який і передається в `merge_candidates`.
    non_person = [e for e in ents if e.kind != "person"]
    if len(non_person) >= 2:
        names = [e.name for e in non_person]
        batches = [
            names[start : start + EMBED_BATCH_SIZE]
            for start in range(0, len(names), EMBED_BATCH_SIZE)
        ]
        emb_meta = CallMeta(step="entities", role="entity_embedder")
        vecs: list[list[float]] = []
        for batch_vecs in pmap(
            lambda batch: ctx.clients.emb.embed(
                batch, task="document", model=embed_model, meta=emb_meta, dim=dim
            ),
            batches,
            ctx.config.concurrency,
        ):
            vecs.extend(batch_vecs)
        candidates = merge_candidates(non_person, vecs, min_cos=min_cos, top=top)

    dec = ctx.clients.decision_for(merge_model, step_cfg.params.get("merge_thinking"))
    dec_meta = CallMeta(step="entities", role="entity_merge", prompt=MERGE_PROMPT)

    def _ask(pair: tuple[int, int]) -> float:
        a, b = by_id[pair[0]], by_id[pair[1]]
        answers = dec.yes_no(
            merge_context(a, b, units_by_id, context_units),
            [merge_question(a, b)],
            model=merge_model,
            meta=dec_meta,
        )
        return float(answers[0].p_yes)

    p_yes = pmap(_ask, candidates, ctx.config.concurrency)
    accepted = [pair for pair, p in zip(candidates, p_yes, strict=True) if p >= p_threshold]
    persons = person_merges(ents)
    pairs = persons + accepted

    merged = apply_merges(ents, pairs)
    mark_generic(merged, len(units), max_share)
    roots = merge_roots([e.id for e in ents], pairs)

    book_ent_of: dict[int, BookEntity] = {}
    for e in merged:
        row = BookEntity(
            id=uuid.uuid4(),
            run_id=run_id,
            name=e.name,
            kind=e.kind,
            kinds=dict(e.kinds),
            generic=e.generic,
            n_units=len(e.unit_ids),
        )
        session.add(row)
        book_ent_of[e.id] = row
    session.flush()

    # Згадка → сутність через (kind, norm_text(name)) → початковий id → корінь злиття.
    orig_of = {(e.kind, norm_text(e.name)): e.id for e in ents}
    for r in used_rows:
        root = roots[orig_of[(r.kind, norm_text(r.name))]]
        r.entity_id = book_ent_of[root].id

    # Пари з кількох сутностей зливаються в один зв'язок.
    link_ents: dict[tuple[uuid.UUID, uuid.UUID], set[uuid.UUID]] = {}
    for e in merged:
        if e.generic:
            continue
        for src, dst in chronology_chain(units, e.unit_ids):
            link_ents.setdefault((src, dst), set()).add(book_ent_of[e.id].id)

    def _date(unit_id: uuid.UUID) -> list[int]:
        key = extract_date(units_by_id[unit_id].text)
        return list(key) if key is not None else []

    for src, dst in sorted(
        link_ents, key=lambda p: (units_by_id[p[0]].order, units_by_id[p[1]].order, p)
    ):
        evidence: dict[str, Any] = {
            "dates": [_date(src), _date(dst)],
            "entity_ids": sorted(str(i) for i in link_ents[(src, dst)]),
        }
        session.add(
            UnitLink(
                run_id=run_id,
                src_unit_id=src,
                dst_unit_id=dst,
                type="precedes",
                source="dates",
                evidence=evidence,
            )
        )
    session.flush()

    return {
        "entities": len(merged),
        "generic": sum(1 for e in merged if e.generic),
        "mentions": len(used_rows),
        "mentions_rejected": n_rejected,
        "merge_candidates": len(candidates),
        "merged_by_decision": len(accepted),
        "merged_persons": len(persons),
        "precedes": len(link_ents),
    }
