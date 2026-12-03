"""Крок chunk_index: нарізка чанків у межах листів і FTS tsvector.

Ембединги рахує окремий крок `chunk_embed`: extract потребує лише тексту чанків,
тож ембединги йдуть паралельно з extract → normalize → ground.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import delete, func, select

from al.chunking import chunk_leaf
from al.db.fts import detect_fts_config
from al.db.models import Chunk, DocNode, Page

if TYPE_CHECKING:
    from al.pipeline import StepContext


def _build_page_map(pages: list[Page]) -> tuple[str, list[tuple[int, int, int]]]:
    parts: list[str] = []
    spans: list[tuple[int, int, int]] = []
    cursor = 0
    for idx, page in enumerate(pages):
        parts.append(page.text)
        end_text = cursor + len(page.text)
        sep = 2 if idx < len(pages) - 1 else 0
        spans.append((page.page_no, cursor, end_text + sep))
        cursor = end_text + sep
    return "\n\n".join(parts), spans


def _pages_for_range(
    char_start: int, char_end: int, page_spans: list[tuple[int, int, int]]
) -> tuple[int, int]:
    if not page_spans:
        return 1, 1
    end_probe = max(char_start, char_end - 1)
    p_start = page_spans[-1][0]
    p_end = page_spans[-1][0]
    for page_no, s, e in page_spans:
        if s <= char_start < e:
            p_start = page_no
            break
    for page_no, s, e in page_spans:
        if s <= end_probe < e:
            p_end = page_no
            break
    if p_end < p_start:
        p_end = p_start
    return p_start, p_end


def run_chunk_index(ctx: StepContext) -> dict[str, object]:
    """Нарізає чанки по листах DocNode і рахує FTS tsvector (без ембедингів)."""
    step_cfg = ctx.config.steps["chunk_index"]
    target_words = int(step_cfg.params.get("target_words", 350))

    pages = (
        ctx.session.execute(select(Page).where(Page.run_id == ctx.run.id).order_by(Page.page_no))
        .scalars()
        .all()
    )
    full_text, page_spans = _build_page_map(list(pages))

    nodes = (
        ctx.session.execute(
            select(DocNode)
            .where(DocNode.run_id == ctx.run.id)
            .order_by(DocNode.char_start, DocNode.ordinal)
        )
        .scalars()
        .all()
    )
    parent_ids = {n.parent_id for n in nodes if n.parent_id is not None}
    leaves = [n for n in nodes if n.id not in parent_ids]

    ctx.session.execute(delete(Chunk).where(Chunk.run_id == ctx.run.id))

    staged: list[tuple[DocNode, int, str, str, int, int]] = []
    ordinal = 0
    for leaf in leaves:
        leaf_text = full_text[leaf.char_start : leaf.char_end]
        spans = chunk_leaf(leaf_text, target_words=target_words)
        for sp in spans:
            chunk_text = leaf_text[sp.char_start : sp.char_end].strip()
            if not chunk_text:
                continue
            g_start = leaf.char_start + sp.char_start
            g_end = leaf.char_start + sp.char_end
            p_start, p_end = _pages_for_range(g_start, g_end, page_spans)
            staged.append((leaf, ordinal, chunk_text, leaf.path, p_start, p_end))
            ordinal += 1

    fts_cfg = detect_fts_config(ctx.session)
    for leaf, ord_idx, text, prefix, p_start, p_end in staged:
        ctx.session.add(
            Chunk(
                run_id=ctx.run.id,
                doc_node_id=leaf.id,
                ordinal=ord_idx,
                text=text,
                prefix=prefix,
                page_start=p_start,
                page_end=p_end,
                embedding=None,  # рахує крок chunk_embed
                tsv=func.to_tsvector(fts_cfg, f"{prefix} {text}"),
            )
        )

    return {
        "leaves": len(leaves),
        "chunks": len(staged),
        "fts_config": fts_cfg,
    }
