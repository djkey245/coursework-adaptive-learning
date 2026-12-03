"""Крок tree: побудова дерева документа та опційне резюме вузлів."""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import BaseModel
from sqlalchemy import delete

from al.db.models import DocNode
from al.llm.base import CallMeta
from al.prompts.registry import render
from al.steps.ingest import read_document
from al.tree import TreeNode, build_tree
from al.tree_llm import (
    SERVICE_MAX_LEVEL,
    ContentsPagesOut,
    ServiceNode,
    ServiceNodesOut,
    TreeStructureOut,
    contents_pages,
    service_node_ids,
    structure_entries,
)

if TYPE_CHECKING:
    from al.pipeline import StepContext


class _SummaryOut(BaseModel):
    summary: str


def run_tree(ctx: StepContext) -> dict[str, object]:
    """Будує DocNode для запуску і за параметром генерує резюме вузлів."""
    step_cfg = ctx.config.steps["tree"]
    params = step_cfg.params
    volume_words = int(params.get("volume_words", 3000))
    do_summaries = bool(params.get("summaries", False))

    doc = read_document(ctx.source_path, fmt=ctx.book.format)
    # Структура книги light-моделлю, коли немає закладок (експеримент 09).
    structure = None
    if params.get("structure", False):
        structure_prompt = str(params.get("structure_prompt", "tree_structure@v1"))
        structure_meta = CallMeta(step="tree", role="tree_structurer", prompt=structure_prompt)

        def _ask(prompt_text: str) -> TreeStructureOut:
            return ctx.clients.gen.generate(
                prompt_text,
                TreeStructureOut,
                model=step_cfg.model,
                meta=structure_meta,
                thinking=params.get("structure_thinking", step_cfg.thinking),
            )

        # Сторінки друкованого змісту визначає модель за першими й останніми сторінками книги.
        contents_prompt = str(params.get("contents_prompt", "tree_contents@v1"))
        contents_meta = CallMeta(step="tree", role="tree_contents", prompt=contents_prompt)

        def _ask_contents(prompt_text: str) -> ContentsPagesOut:
            return ctx.clients.gen.generate(
                prompt_text,
                ContentsPagesOut,
                model=step_cfg.model,
                meta=contents_meta,
                thinking=params.get("structure_thinking", step_cfg.thinking),
            )

        def structure(d, bounds):  # type: ignore[no-untyped-def]
            toc = contents_pages(d, _ask_contents, lambda **v: render(contents_prompt, **v))
            return structure_entries(
                d, bounds, _ask, lambda **v: render(structure_prompt, **v), contents=toc
            )

    result = build_tree(
        doc,
        volume_words=volume_words,
        structure=structure,
        use_toc=bool(params.get("use_toc", True)),
    )
    if ctx.book.title:
        result.root.title = ctx.book.title

    ctx.session.execute(delete(DocNode).where(DocNode.run_id == ctx.run.id))

    created_nodes: list[tuple[DocNode, TreeNode]] = []
    ordinal_counter = 0

    def _insert(node: TreeNode, parent_id: object | None, prefix_parts: list[str]) -> None:
        nonlocal ordinal_counter
        parts = [*prefix_parts, node.title]
        path = " > ".join(parts)
        db_node = DocNode(
            run_id=ctx.run.id,
            parent_id=parent_id,
            level=node.level,
            ordinal=ordinal_counter,
            title=node.title,
            page_start=node.page_start,
            page_end=node.page_end,
            char_start=node.char_start,
            char_end=node.char_end,
            path=path,
            summary=None,
        )
        ordinal_counter += 1
        ctx.session.add(db_node)
        ctx.session.flush()
        created_nodes.append((db_node, node))
        for child in node.children:
            _insert(child, db_node.id, parts)

    _insert(result.root, None, [])

    service = 0
    if params.get("service_sections", True):
        service = _mark_service(ctx, created_nodes, result.full_text)

    summarized = 0
    if do_summaries:
        prompt_ref = step_cfg.prompt or "tree_summary@v1"
        summary_targets: list[tuple[DocNode, str]] = []
        for db_node, tree_node in created_nodes:
            if db_node.level <= 2:
                snippet = result.full_text[tree_node.char_start : tree_node.char_end][:12000]
                prompt_text = render(
                    prompt_ref,
                    language=doc.language,
                    title=db_node.path,
                    text=snippet,
                )
                summary_targets.append((db_node, prompt_text))
        if summary_targets:
            meta = CallMeta(step="tree", role="tree_summarizer", prompt=prompt_ref)
            prompts = [prompt_text for _node, prompt_text in summary_targets]
            if step_cfg.mode == "batch":
                outs = ctx.clients.gen.generate_batch(
                    prompts,
                    _SummaryOut,
                    model=step_cfg.model,
                    meta=meta,
                    thinking=step_cfg.thinking,
                    job_name=getattr(ctx, "pending_batch_job", None),
                    wait=getattr(ctx, "wait_batch", True),
                )
            else:
                outs = [
                    ctx.clients.gen.generate(
                        prompt_text,
                        _SummaryOut,
                        model=step_cfg.model,
                        meta=meta,
                        thinking=step_cfg.thinking,
                    )
                    for prompt_text in prompts
                ]
            for (db_node, _prompt), out in zip(summary_targets, outs, strict=True):
                db_node.summary = out.summary
                summarized += 1

    return {
        "strategy": result.strategy,
        "nodes": len(created_nodes),
        "service_nodes": service,
        "summarized": summarized,
    }


def _mark_service(ctx: StepContext, created: list[tuple[DocNode, TreeNode]], full_text: str) -> int:
    """Позначає службові розділи (рішення моделі) і всі їхні підрозділи; повертає кількість."""
    step_cfg = ctx.config.steps["tree"]
    prompt_ref = str(step_cfg.params.get("service_prompt", "tree_service@v1"))
    meta = CallMeta(step="tree", role="tree_service", prompt=prompt_ref)
    root_prefix = len(created[0][0].path) + len(" > ") if created else 0
    nodes = [
        ServiceNode(
            id=i,
            level=db.level,
            path=db.path[root_prefix:].replace(" > ", " › "),
            page_start=db.page_start,
            page_end=db.page_end,
            preview=full_text[tree.char_start : tree.char_end][:400],
        )
        for i, (db, tree) in enumerate(created)
        if 1 <= db.level <= SERVICE_MAX_LEVEL
    ]

    def ask(prompt_text: str) -> ServiceNodesOut:
        return ctx.clients.gen.generate(
            prompt_text,
            ServiceNodesOut,
            model=step_cfg.model,
            meta=meta,
            thinking=step_cfg.params.get("structure_thinking", step_cfg.thinking),
        )

    flagged = service_node_ids(nodes, ask, lambda **v: render(prompt_ref, **v))
    marked: set[object] = set()
    # Вузли вставлено в прямому порядку обходу: батько завжди перед дітьми.
    for i, (db, _tree) in enumerate(created):
        if i in flagged or db.parent_id in marked:
            db.is_service = True
            marked.add(db.id)
    ctx.session.flush()
    for db, _tree in created:
        if db.is_service:
            ctx.event("service_section", {"node_id": str(db.id), "title": db.title})
    return len(marked)
