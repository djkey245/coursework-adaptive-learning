"""Відбір цільових сфер графа під навчальну ціль учня."""

from __future__ import annotations

from uuid import UUID

from al.config import RoadmapParams
from al.graph import GraphView
from al.llm.base import CallMeta, DecisionClient
from al.roadmap.model import TargetResult

BATCH_SIZE = 1000


def select_targets(
    goal: str,
    graph: GraphView,
    dec: DecisionClient,
    params: RoadmapParams,
    *,
    model: str = "gemini-decision-1",
    prompt_ref: str | None = "roadmap_targets@v1",
) -> TargetResult:
    """Оцінює релевантність кожної сфери цілі через dec.yes_no."""
    ordered = sorted(graph.spheres.values(), key=lambda s: s.book_order)
    if not ordered:
        return TargetResult(spheres=[], needs_clarification=True, probs={})

    catalog_lines = [f"- {s.name}: {s.description}" for s in ordered]
    context = f"Ціль учня: {goal}\n\nКаталог сфер:\n" + "\n".join(catalog_lines)
    questions = [f"Чи потрібна сфера «{s.name}» для досягнення цілі: «{goal}»?" for s in ordered]

    meta = CallMeta(step="roadmap_targets", role="target_selector", prompt=prompt_ref)
    answers = []
    for start in range(0, len(questions), BATCH_SIZE):
        batch = questions[start : start + BATCH_SIZE]
        answers.extend(dec.yes_no(context, batch, model=model, meta=meta))

    probs: dict[UUID, float] = {}
    selected: list[UUID] = []
    for s, ans in zip(ordered, answers, strict=True):
        p = float(ans.p_yes)
        probs[s.id] = p
        if p >= params.target_threshold:
            selected.append(s.id)

    # Широка ціль («уся книга») — валідна: учень може хотіти освоїти книгу повністю
    # (ADR-0020). Уточнення потрібне лише тоді, коли не підійшла жодна сфера.
    return TargetResult(
        spheres=selected,
        needs_clarification=not selected,
        probs=probs,
    )
