"""Крок extract: виділення сфер понять та одиниць знання з перевіркою доказів."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from al.db.models import Chunk, DocNode, Sphere, Unit
from al.llm.base import BatchPendingError, CallMeta
from al.parallel import pmap
from al.prompts.registry import render
from al.quotes import MAX_SPAN_CHARS, find_quote
from al.service_sections import is_service_title
from al.windows import plan_windows

if TYPE_CHECKING:
    from al.pipeline import StepContext


class UnitOut(BaseModel):
    type: Literal["fact", "definition", "principle", "procedure"]
    text: str
    # Короткі мітки фрагментів (c1, c2, …) у межах виклику, а не UUID:
    # менше вихідних токенів і стабільний промпт між запусками (кеш).
    ev: list[str]
    quote_start: str
    # Кінець останнього речення, якщо ОЗ спирається на кілька сусідніх (extract@v3+).
    quote_end: str = ""


class SphereOut(BaseModel):
    name: str
    description: str
    units: list[UnitOut] = Field(default_factory=list)


class ExtractOut(BaseModel):
    spheres: list[SphereOut] = Field(default_factory=list)


def _collect_subtree_node_ids(
    root_id: uuid.UUID, children_by_parent: dict[uuid.UUID | None, list[DocNode]]
) -> set[uuid.UUID]:
    result = {root_id}
    stack = [root_id]
    while stack:
        cur = stack.pop()
        for child in children_by_parent.get(cur, []):
            if child.id not in result:
                result.add(child.id)
                stack.append(child.id)
    return result


# Найбільший обсяг тексту вузла на один виклик extract (≈15 тис. токенів). Більший
# вузол ділиться на послідовні групи чанків: інакше зламане дерево (уся книга під
# одним вузлом) дає один виклик на сотні тисяч токенів і кілька сфер на всю книгу.
DEFAULT_MAX_CALL_CHARS = 60_000

# Ембединги назв сфер ідуть Batch API лише від такої кількості. Менше — синхронно:
# окрема batch-задача на кількасот коротких рядків чекає в черзі Google ≈2 хв
# (прогін `ecee4b04`: 124 сфери, 09:08:59 → 09:11:06), а економія — частки цента.
SPHERE_EMBED_BATCH_MIN = 2000


# Перевірка щільності графа. У здорових прогонах (експеримент 05) — 13–27 сфер і
# 37–85 ОЗ на 100 тис. символів; у зламаному (уся книга під одним вузлом дерева) —
# 0.4 і 0.7. Пороги вчетверо нижчі за найгірший здоровий прогін. Малі книги не
# перевіряються: там кілька сфер — норма.
MIN_SPHERES_PER_100K = 3.0
MIN_UNITS_PER_100K = 8.0
DENSITY_MIN_CHARS = 50_000


class SparseExtraction(Exception):
    """Extract дав аномально мало сфер чи ОЗ для обсягу книги — ймовірно, зламане дерево."""


def _check_density(chars: int, spheres: int, units: int, params: dict[str, object]) -> None:
    min_chars = int(params.get("density_min_chars", DENSITY_MIN_CHARS))  # type: ignore[arg-type]
    if chars < min_chars:
        return
    per = 100_000 / chars
    min_sph = float(params.get("min_spheres_per_100k", MIN_SPHERES_PER_100K))  # type: ignore[arg-type]
    min_units = float(params.get("min_units_per_100k", MIN_UNITS_PER_100K))  # type: ignore[arg-type]
    sph_density, unit_density = spheres * per, units * per
    if sph_density < min_sph or unit_density < min_units:
        raise SparseExtraction(
            f"Граф аномально розріджений: {sph_density:.1f} сфер на 100 тис. символів "
            f"(мінімум {min_sph}), {unit_density:.1f} ОЗ (мінімум {min_units}); "
            f"{spheres} сфер і {units} ОЗ на {chars} символів. "
            "Імовірно, дерево документа зламане (перевірте tree)."
        )


def _group_chunks(chunks: list[Chunk], max_chars: int) -> list[list[Chunk]]:
    """Ділить чанки вузла на послідовні групи, кожна до `max_chars` символів тексту."""
    groups: list[list[Chunk]] = []
    current: list[Chunk] = []
    size = 0
    for ch in chunks:
        n = len(ch.text)
        if current and size + n > max_chars:
            groups.append(current)
            current, size = [], 0
        current.append(ch)
        size += n
    if current:
        groups.append(current)
    return groups


def run_extract(ctx: StepContext) -> dict[str, object]:
    """Виділяє сфери та ОЗ по вузлах дерева рівня extract.params.level."""
    step_cfg = ctx.config.steps["extract"]
    target_level = int(step_cfg.params.get("level", 1))
    max_call_chars = int(step_cfg.params.get("max_call_chars", DEFAULT_MAX_CALL_CHARS))
    # Вікно цитати: думку книги часто пояснюють кілька речень, і займенник у
    # першому реченні розкривається в сусідньому. Межі обирає модель (quote_end);
    # примусовий мінімум у 2 речення додавав зайве (експеримент 08, частина 4).
    quote_window = {
        "min_sentences": int(step_cfg.params.get("quote_min_sentences", 1)),
        "max_sentences": int(step_cfg.params.get("quote_max_sentences", 4)),
        "max_chars": int(step_cfg.params.get("quote_max_chars", MAX_SPAN_CHARS)),
    }
    prompt_ref = step_cfg.prompt or "extract@v7"
    out_schema = ExtractOut

    embed_cfg = ctx.config.steps["chunk_index"]
    embed_dim = int(embed_cfg.params.get("dim", 1536))

    nodes = (
        ctx.session.execute(
            select(DocNode).where(DocNode.run_id == ctx.run.id).order_by(DocNode.ordinal)
        )
        .scalars()
        .all()
    )
    children_by_parent: dict[uuid.UUID | None, list[DocNode]] = {}
    for n in nodes:
        children_by_parent.setdefault(n.parent_id, []).append(n)

    call_nodes = [n for n in nodes if n.level == target_level]
    if not call_nodes:
        # Якщо дерево пласке (немає рівня 1), беремо листи
        call_nodes = [n for n in nodes if not children_by_parent.get(n.id)]

    all_chunks = (
        ctx.session.execute(select(Chunk).where(Chunk.run_id == ctx.run.id).order_by(Chunk.ordinal))
        .scalars()
        .all()
    )
    # Службові розділи (передмова, подяки, «О книге», відповіді) — не навчальний
    # матеріал: їхні чанки не йдуть в extract, тож і сфер з них не буде.
    service_ids: set[uuid.UUID] = set()
    if step_cfg.params.get("skip_service_sections", True):
        for n in nodes:
            if n.level >= 1 and n.id not in service_ids and is_service_title(n.title):
                service_ids |= _collect_subtree_node_ids(n.id, children_by_parent)
                ctx.event("service_section_skipped", {"node_id": str(n.id), "title": n.title})
    chunks_by_node: dict[uuid.UUID, list[Chunk]] = {}
    for ch in all_chunks:
        if ch.doc_node_id not in service_ids:
            chunks_by_node.setdefault(ch.doc_node_id, []).append(ch)

    # Ідемпотентність: очищаємо попередні результати кроку для цього запуску.
    ctx.session.execute(delete(Unit).where(Unit.run_id == ctx.run.id))
    ctx.session.execute(delete(Sphere).where(Sphere.run_id == ctx.run.id))
    ctx.session.flush()

    language = ctx.book.language or "uk"
    staged_spheres: list[tuple[DocNode, SphereOut, dict[str, Chunk]]] = []

    jobs: list[tuple[DocNode, str, dict[str, Chunk]]] = []
    windows: list[tuple[DocNode, list[Chunk]]] = []
    if "max_pages" in step_cfg.params:
        # Логічні вікна (експеримент 09): розділ цілком, якщо ≤ max_pages сторінок,
        # інакше — його підрозділи; малі сусідні підрозділи об'єднуються.
        # Корінь книги розкладається сам: його власний текст (до першого заголовка)
        # стає окремим вікном і не губиться.
        roots = [n for n in nodes if n.parent_id is None]
        for w in plan_windows(
            roots,  # type: ignore[arg-type]
            children_by_parent,  # type: ignore[arg-type]
            chunks_by_node,  # type: ignore[arg-type]
            max_pages=int(step_cfg.params["max_pages"]),  # type: ignore[arg-type]
            merge=bool(step_cfg.params.get("merge_windows", True)),
        ):
            windows.append((w.anchor, w.chunks))  # type: ignore[arg-type]
    else:
        for node in call_nodes:
            subtree_ids = _collect_subtree_node_ids(node.id, children_by_parent)
            node_chunks: list[Chunk] = []
            for nid in subtree_ids:
                node_chunks.extend(chunks_by_node.get(nid, []))
            node_chunks.sort(key=lambda c: c.ordinal)
            if node_chunks:
                windows.append((node, node_chunks))

    for node, node_chunks in windows:
        for group in _group_chunks(node_chunks, max_call_chars):
            label_map = {f"c{i}": ch for i, ch in enumerate(group, start=1)}
            formatted_chunks = "\n\n".join(
                f"[{label} | стор. {ch.page_start}-{ch.page_end}]\n{ch.text}"
                for label, ch in label_map.items()
            )
            prompt_text = render(
                prompt_ref,
                language=language,
                node_path=node.path,
                chunks=formatted_chunks,
            )
            jobs.append((node, prompt_text, label_map))

    meta = CallMeta(step="extract", role="extractor", prompt=prompt_ref)
    wait_batch = getattr(ctx, "wait_batch", True)
    pending_job = getattr(ctx, "pending_batch_job", None)
    pending_phase = getattr(ctx, "pending_batch_phase", None)
    if jobs:
        if step_cfg.mode == "batch":
            try:
                outs = ctx.clients.gen.generate_batch(
                    [job[1] for job in jobs],
                    out_schema,
                    model=step_cfg.model,
                    meta=meta,
                    thinking=step_cfg.thinking,
                    job_name=pending_job if pending_phase != "embed" else None,
                    wait=wait_batch,
                )
            except BatchPendingError as exc:
                exc.phase = "generate"
                raise
        else:
            outs = pmap(
                lambda job: ctx.clients.gen.generate(
                    job[1],
                    out_schema,
                    model=step_cfg.model,
                    meta=meta,
                    thinking=step_cfg.thinking,
                ),
                jobs,
                ctx.config.concurrency,
                on_done=ctx.progress_counter(len(jobs)),
            )
    else:
        outs = []
    for (node, _prompt, label_map), out in zip(jobs, outs, strict=True):
        for sp_out in out.spheres:
            staged_spheres.append((node, sp_out, label_map))

    sphere_texts = [f"{sp.name}. {sp.description}" for _n, sp, _cm in staged_spheres]
    sphere_embeddings: list[list[float]] = []
    if sphere_texts:
        emb_meta = CallMeta(step="extract", role="sphere_embedder")
        batch_min = int(step_cfg.params.get("sphere_embed_batch_min", SPHERE_EMBED_BATCH_MIN))
        if embed_cfg.mode == "batch" and len(sphere_texts) >= batch_min:
            try:
                sphere_embeddings = ctx.clients.emb.embed_batch(
                    sphere_texts,
                    task="document",
                    model=embed_cfg.model,
                    meta=emb_meta,
                    dim=embed_dim,
                    job_name=pending_job if pending_phase == "embed" else None,
                    wait=wait_batch,
                )
            except BatchPendingError as exc:
                exc.phase = "embed"
                raise
        else:
            emb_batches = [
                sphere_texts[start : start + 100] for start in range(0, len(sphere_texts), 100)
            ]
            batch_vecs = pmap(
                lambda batch: ctx.clients.emb.embed(
                    batch,
                    task="document",
                    model=embed_cfg.model,
                    meta=emb_meta,
                    dim=embed_dim,
                ),
                emb_batches,
                ctx.config.concurrency,
            )
            for vecs in batch_vecs:
                sphere_embeddings.extend(vecs)

    total_units = 0
    rejected_units = 0
    empty_spheres = 0

    for book_order, ((node, sp_out, label_map), vec) in enumerate(
        zip(staged_spheres, sphere_embeddings, strict=True)
    ):
        sphere = Sphere(
            run_id=ctx.run.id,
            origin="llm",
            status="proposed",
            model=step_cfg.model,
            name=sp_out.name.strip(),
            description=sp_out.description.strip(),
            language=language,
            doc_node_id=node.id,
            book_order=book_order,
            embedding=vec,
        )
        ctx.session.add(sphere)
        ctx.session.flush()

        valid_unit_count = 0
        for u_out in sp_out.units:
            total_units += 1
            labels = [lbl.strip() for lbl in u_out.ev]
            ev_chunks = [label_map[lbl] for lbl in labels if lbl in label_map]
            has_invalid = not labels or len(ev_chunks) != len(labels)

            def _unit(
                status: str,
                reason: str | None,
                chunk_ids: list[uuid.UUID],
                quote: str,
                *,
                _sphere: Sphere = sphere,
                _u: UnitOut = u_out,
            ) -> Unit:
                return Unit(
                    # id задаємо явно: згадки сутностей посилаються на ОЗ до flush.
                    id=uuid.uuid4(),
                    run_id=ctx.run.id,
                    sphere_id=_sphere.id,
                    origin="llm",
                    status=status,
                    status_reason=reason,
                    model=step_cfg.model,
                    evidence_chunk_ids=chunk_ids,
                    type=_u.type,
                    text=_u.text.strip(),
                    language=language,
                    quote=quote,
                )

            if has_invalid or not ev_chunks:
                rejected_units += 1
                ctx.session.add(
                    _unit(
                        "rejected",
                        "invalid_evidence",
                        [c.id for c in ev_chunks],
                        u_out.quote_start.strip(),
                    )
                )
                ctx.event(
                    "invalid_evidence",
                    {
                        "sphere_id": str(sphere.id),
                        "sphere_name": sphere.name,
                        "unit_text": u_out.text,
                        "raw_labels": u_out.ev,
                    },
                )
                continue

            # Цитата: шукаємо якір спершу у вказаних фрагментах, потім у решті фрагментів виклику.
            quote: str | None = None
            quote_chunk: Chunk | None = None
            search_order = ev_chunks + [c for c in label_map.values() if c not in ev_chunks]
            for ch in search_order:
                quote = find_quote(
                    u_out.quote_start, ch.text, end_anchor=u_out.quote_end or None, **quote_window
                )
                if quote:
                    quote_chunk = ch
                    break

            if not quote or quote_chunk is None:
                rejected_units += 1
                ctx.session.add(
                    _unit(
                        "rejected",
                        "quote_not_found",
                        [c.id for c in ev_chunks],
                        u_out.quote_start.strip(),
                    )
                )
                ctx.event(
                    "quote_not_found",
                    {
                        "sphere_id": str(sphere.id),
                        "sphere_name": sphere.name,
                        "unit_text": u_out.text,
                        "quote_start": u_out.quote_start,
                    },
                )
                continue

            chunk_ids = [c.id for c in ev_chunks]
            if quote_chunk.id not in chunk_ids:
                chunk_ids.insert(0, quote_chunk.id)
            valid_unit_count += 1
            unit = _unit("proposed", None, chunk_ids, quote)
            ctx.session.add(unit)

        if valid_unit_count == 0:
            empty_spheres += 1
            ctx.event(
                "empty_sphere",
                {"sphere_id": str(sphere.id), "name": sphere.name},
            )

    _check_density(
        sum(len(ch.text) for ch in all_chunks if ch.doc_node_id not in service_ids),
        len(staged_spheres),
        total_units,
        step_cfg.params,
    )
    stats: dict[str, object] = {
        "spheres": len(staged_spheres),
        "units": total_units,
        "rejected_units": rejected_units,
        "empty_spheres": empty_spheres,
        "service_chunks_skipped": sum(1 for ch in all_chunks if ch.doc_node_id in service_ids),
    }
    return stats
