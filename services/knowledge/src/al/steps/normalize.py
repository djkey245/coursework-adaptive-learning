"""Крок normalize: злиття дублікатів сфер понять через pgvector + decision choice."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import select

from al.db.models import Sphere, Unit
from al.llm.base import CallMeta
from al.parallel import pmap
from al.relations.entities import norm_text
from al.vectors import cosine_matrix

if TYPE_CHECKING:
    from al.pipeline import StepContext


class _UnionFind:
    def __init__(self, items: list[uuid.UUID], order: dict[uuid.UUID, int]) -> None:
        self.parent = {x: x for x in items}
        self.order = order

    def find(self, x: uuid.UUID) -> uuid.UUID:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: uuid.UUID, b: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID]:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return ra, rb
        if self.order[ra] <= self.order[rb]:
            self.parent[rb] = ra
            return ra, rb
        self.parent[ra] = rb
        return rb, ra


def _name_key(name: str) -> str:
    """Ключ точного збігу назв: регістр, пробіли, лапки, «ё»; без крайньої пунктуації."""
    return norm_text(name).replace("ё", "е").strip(" .,;:!?-\"'«»")


def run_normalize(ctx: StepContext) -> dict[str, object]:
    """Знаходить дублікати сфер серед кандидатів pgvector і зливає їх у канонічну."""
    step_cfg = ctx.config.steps["normalize"]
    sim_threshold = float(step_cfg.params.get("sim_threshold", 0.85))
    top_k = int(step_cfg.params.get("k", 8))
    p_threshold = float(step_cfg.params.get("p_threshold", 0.6))

    spheres = (
        ctx.session.execute(
            select(Sphere)
            .where(Sphere.run_id == ctx.run.id, Sphere.merged_into.is_(None))
            .order_by(Sphere.book_order)
        )
        .scalars()
        .all()
    )
    if not spheres:
        return {"checked": 0, "merged": 0}

    units = ctx.session.execute(select(Unit).where(Unit.run_id == ctx.run.id)).scalars().all()
    quote_by_sphere: dict[uuid.UUID, str] = {}
    for u in units:
        if u.sphere_id not in quote_by_sphere and u.status != "rejected":
            quote_by_sphere[u.sphere_id] = u.quote
    for u in units:
        if u.sphere_id not in quote_by_sphere:
            quote_by_sphere[u.sphere_id] = u.quote

    sphere_by_id = {s.id: s for s in spheres}
    order_map = {s.id: s.book_order for s in spheres}
    uf = _UnionFind(list(sphere_by_id.keys()), order_map)
    merge_probs: dict[uuid.UUID, float] = {}

    # Однакові назви — одне поняття: зливаємо без моделі. Інакше кандидати з однаковою
    # назвою дублюють варіанти `choice`, ймовірність розмазується між ними, а один
    # виклик зливає щонайбільше одну копію (10× «Динамическое программирование»).
    by_name: dict[str, Sphere] = {}
    same_name = 0
    for s in spheres:
        first = by_name.setdefault(_name_key(s.name), s)
        if first is not s:
            uf.union(first.id, s.id)
            same_name += 1

    sims = cosine_matrix([s.embedding for s in spheres])
    jobs: list[tuple[Sphere, list[Sphere], str, str]] = []
    for i, s in enumerate(spheres):
        if s.embedding is None:
            continue
        cand_idx = [
            j
            for j, other in enumerate(spheres)
            if j != i
            and other.embedding is not None
            and uf.find(other.id) != uf.find(s.id)
            and float(sims[i, j]) >= sim_threshold
        ]
        if not cand_idx:
            continue
        cand_idx.sort(key=lambda j: (-round(float(sims[i, j]), 12), spheres[j].book_order))
        # Один представник на групу злиття: варіанти `choice` не повторюються.
        seen_roots: set[uuid.UUID] = set()
        candidates: list[Sphere] = []
        for j in cand_idx:
            root = uf.find(spheres[j].id)
            if root not in seen_roots:
                seen_roots.add(root)
                candidates.append(spheres[j])
            if len(candidates) == top_k:
                break
        lines = [
            f"Цільова сфера: «{s.name}»\nОпис: {s.description}\nЦитата: {quote_by_sphere.get(s.id, '')}",
            "\nКандидати:",
        ]
        for idx, c in enumerate(candidates, start=1):
            lines.append(
                f"{idx}. «{c.name}» — {c.description} (Цитата: {quote_by_sphere.get(c.id, '')})"
            )
        context = "\n".join(lines)
        question = f"Яка сфера означає те саме поняття, що «{s.name}»?"
        jobs.append((s, candidates, context, question))

    meta = CallMeta(step="normalize", role="normalizer", prompt=step_cfg.prompt)
    choices = pmap(
        lambda job: ctx.clients.decision_for(step_cfg.model, step_cfg.thinking).choice(
            context=job[2],
            question=job[3],
            options=[c.name for c in job[1]],
            model=step_cfg.model,
            meta=meta,
            allow_none=True,
        ),
        jobs,
        ctx.config.concurrency,
    )

    checked = 0
    for (s, candidates, _context, _question), choice in zip(jobs, choices, strict=True):
        if not any(uf.find(c.id) != uf.find(s.id) for c in candidates):
            continue
        checked += 1
        if choice.index is not None and choice.index < len(candidates):
            chosen = candidates[choice.index]
            if uf.find(s.id) == uf.find(chosen.id):
                continue
            prob = choice.probs[choice.index] if choice.index < len(choice.probs) else 0.0
            if prob >= p_threshold:
                _canonical, absorbed = uf.union(s.id, chosen.id)
                merge_probs[absorbed] = prob

    merged_count = 0
    for s in spheres:
        canonical_id = uf.find(s.id)
        if canonical_id == s.id:
            continue
        merged_count += 1
        prob = merge_probs.get(s.id, 1.0)
        s.merged_into = canonical_id
        s.status = "rejected"
        s.status_reason = "merged"
        s.p = prob

        for u in units:
            if u.sphere_id == s.id:
                u.sphere_id = canonical_id

        ctx.event(
            "merge",
            {
                "canonical": str(canonical_id),
                "merged": str(s.id),
                "p": prob,
                "same_name": s.id not in merge_probs,
            },
        )

    return {"checked": checked, "merged": merged_count, "same_name": same_name}
