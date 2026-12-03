"""Крок chunk_embed: ембединги чанків (паралельно з extract → normalize → ground).

Налаштування бере з розділу `chunk_index` конфігу. Ембединги чанків потрібні лише
кроку `bind`, тому їх можна рахувати, поки йде extract.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import select

from al.db.models import Chunk
from al.llm.base import CallMeta
from al.parallel import pmap

if TYPE_CHECKING:
    from al.pipeline import StepContext

EMBED_BATCH_SIZE = 100


def run_chunk_embed(ctx: StepContext) -> dict[str, object]:
    """Рахує ембединги всіх чанків запуску батчами по 100."""
    step_cfg = ctx.config.steps["chunk_index"]
    dim = int(step_cfg.params.get("dim", 1536))
    chunks = list(
        ctx.session.execute(select(Chunk).where(Chunk.run_id == ctx.run.id).order_by(Chunk.ordinal))
        .scalars()
        .all()
    )
    texts = [f"{ch.prefix}\n{ch.text}" for ch in chunks]
    meta = CallMeta(step="chunk_embed", role="embedder", prompt=step_cfg.prompt)
    embeddings: list[list[float]] = []
    if texts:
        if step_cfg.mode == "batch":
            embeddings = ctx.clients.emb.embed_batch(
                texts,
                task="document",
                model=step_cfg.model,
                meta=meta,
                dim=dim,
                job_name=getattr(ctx, "pending_batch_job", None),
                wait=getattr(ctx, "wait_batch", True),
            )
        else:
            batches = [
                texts[start : start + EMBED_BATCH_SIZE]
                for start in range(0, len(texts), EMBED_BATCH_SIZE)
            ]
            for vecs in pmap(
                lambda batch: ctx.clients.emb.embed(
                    batch, task="document", model=step_cfg.model, meta=meta, dim=dim
                ),
                batches,
                ctx.config.concurrency,
            ):
                embeddings.extend(vecs)

    for ch, vec in zip(chunks, embeddings, strict=True):
        ch.embedding = vec
    return {"chunks": len(chunks), "dim": dim}
