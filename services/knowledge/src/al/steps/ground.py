"""Крок ground: масова перевірка підтвердження ОЗ її фрагментами через yes/no."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import select

from al.db.models import Chunk, DocNode, Sphere, Unit
from al.llm.base import CallMeta
from al.parallel import pmap
from al.steps.bind import _chapter_node_map

if TYPE_CHECKING:
    from al.pipeline import StepContext


def run_ground(ctx: StepContext) -> dict[str, object]:
    """Групує неприбрані ОЗ за розділом рівня 1 та перевіряє grounding через dec.yes_no."""
    step_cfg = ctx.config.steps["ground"]
    p_threshold = float(step_cfg.params.get("p_threshold", 0.5))

    nodes = ctx.session.execute(select(DocNode).where(DocNode.run_id == ctx.run.id)).scalars().all()
    chapter_of = _chapter_node_map(list(nodes))

    spheres = (
        ctx.session.execute(
            select(Sphere).where(Sphere.run_id == ctx.run.id, Sphere.merged_into.is_(None))
        )
        .scalars()
        .all()
    )
    sphere_chapter: dict[uuid.UUID, uuid.UUID | None] = {}
    for s in spheres:
        if s.doc_node_id is not None:
            sphere_chapter[s.id] = chapter_of.get(s.doc_node_id, s.doc_node_id)
        else:
            sphere_chapter[s.id] = None

    chunks = ctx.session.execute(select(Chunk).where(Chunk.run_id == ctx.run.id)).scalars().all()
    chunk_by_id = {c.id: c for c in chunks}

    units = (
        ctx.session.execute(
            select(Unit)
            .where(Unit.run_id == ctx.run.id, Unit.status != "rejected")
            .order_by(Unit.created_at, Unit.id)
        )
        .scalars()
        .all()
    )
    if not units:
        return {"checked": 0, "ungrounded": 0, "calls": 0}

    groups: dict[uuid.UUID | None, list[Unit]] = {}
    for u in units:
        chap_id = sphere_chapter.get(u.sphere_id)
        groups.setdefault(chap_id, []).append(u)

    meta = CallMeta(step="ground", role="grounder", prompt=step_cfg.prompt)
    checked = 0
    ungrounded = 0
    calls = 0

    jobs: list[tuple[list[Unit], str, list[str]]] = []
    for _chap_id, group_units in groups.items():
        ref_ids: list[uuid.UUID] = []
        seen_ids: set[uuid.UUID] = set()
        for u in group_units:
            for cid in u.evidence_chunk_ids:
                if cid in chunk_by_id and cid not in seen_ids:
                    seen_ids.add(cid)
                    ref_ids.append(cid)

        # Короткі мітки f1, f2, … за порядком у книзі: стабільні між запусками (кеш).
        ref_ids.sort(key=lambda cid: chunk_by_id[cid].ordinal)
        label_of = {cid: f"f{i}" for i, cid in enumerate(ref_ids, start=1)}
        context = "\n\n".join(f"[{label_of[cid]}]\n{chunk_by_id[cid].text}" for cid in ref_ids)
        questions: list[str] = []
        for u in group_units:
            labels = [label_of[c] for c in u.evidence_chunk_ids if c in label_of]
            label_txt = ", ".join(labels) if labels else "?"
            questions.append(f"Чи підтверджує фрагмент [{label_txt}] твердження: «{u.text}»?")
        jobs.append((group_units, context, questions))

    all_answers = pmap(
        lambda job: ctx.clients.decision_for(step_cfg.model, step_cfg.thinking).yes_no(
            job[1],
            job[2],
            model=step_cfg.model,
            meta=meta,
        ),
        jobs,
        ctx.config.concurrency,
        on_done=ctx.progress_counter(len(jobs)),
    )
    calls = len(jobs)

    for (group_units, _context, _questions), answers in zip(jobs, all_answers, strict=True):
        for u, ans in zip(group_units, answers, strict=True):
            checked += 1
            u.p = float(ans.p_yes)
            if ans.p_yes < p_threshold:
                ungrounded += 1
                u.status = "rejected"
                u.status_reason = "ungrounded"
                ctx.event(
                    "ungrounded",
                    {
                        "unit_id": str(u.id),
                        "p": float(ans.p_yes),
                        "text": u.text,
                    },
                )

    return {"checked": checked, "ungrounded": ungrounded, "calls": calls}
