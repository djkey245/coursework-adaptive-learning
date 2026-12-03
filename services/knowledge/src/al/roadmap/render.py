"""Оформлення етапів роадмапу (1 виклик LLM) та рендер у Markdown."""

from __future__ import annotations

from pydantic import BaseModel, Field

from al.graph import GraphView
from al.llm.base import CallMeta, GenerativeClient
from al.prompts.registry import render as render_prompt
from al.roadmap.mastery import summary_text
from al.roadmap.model import FunnelAnswers, Roadmap


class StageRenderOut(BaseModel):
    index: int
    title: str
    objective: str
    why: str


class RoadmapRenderOut(BaseModel):
    stages: list[StageRenderOut] = Field(default_factory=list)


def render(
    roadmap: Roadmap,
    graph: GraphView,
    answers: FunnelAnswers,
    gen: GenerativeClient,
    model: str,
    *,
    prompt_ref: str | None = "roadmap_render@v2",
    thinking: str | int | None = None,
) -> Roadmap:
    """Оформлює назви, цілі й мотивацію етапів одним викликом gen, не змінюючи sphere_ids."""
    if not roadmap.stages:
        return roadmap

    stage_blocks: list[str] = []
    for st in roadmap.stages:
        sp_lines = [
            f"  - {graph.spheres[sid].name}: {graph.spheres[sid].description}"
            for sid in st.sphere_ids
            if sid in graph.spheres
        ]
        stage_blocks.append(f"Етап index={st.index} ({st.minutes} хв):\n" + "\n".join(sp_lines))

    ms = roadmap.mastery
    mastery_text = summary_text(
        graph,
        ms.known if ms else [],
        ms.focus if ms else [],
        answered=ms is not None and ms.answered > 0,
    )
    prompt_text = render_prompt(
        prompt_ref or "roadmap_render@v2",
        goal=roadmap.goal or answers.goal,
        purpose=answers.purpose or "other",
        stages="\n\n".join(stage_blocks),
        mastery=mastery_text,
    )
    out = gen.generate(
        prompt_text,
        RoadmapRenderOut,
        model=model,
        meta=CallMeta(step="roadmap_render", role="roadmap_writer", prompt=prompt_ref),
        thinking=thinking,
    )
    by_idx = {item.index: item for item in out.stages}
    updated_stages = []
    for st in roadmap.stages:
        rendered = by_idx.get(st.index)
        if rendered is not None:
            updated_stages.append(
                st.model_copy(
                    update={
                        "title": rendered.title,
                        "objective": rendered.objective,
                        "why": rendered.why,
                    }
                )
            )
        else:
            updated_stages.append(st)
    return roadmap.model_copy(update={"stages": updated_stages})


def render_markdown(roadmap: Roadmap, graph: GraphView) -> str:
    """Формує читабельний Markdown-роадмап із точними цитатами та сторінками з графа."""
    lines = [
        f"# Персональний роадмап: {roadmap.goal}",
        "",
        f"- Загальний час: {roadmap.total_minutes} хв",
        f"- Тижнів у розкладі: {len(roadmap.weeks)}",
    ]
    if roadmap.fits_deadline is not None:
        lines.append(f"- Вкладається в дедлайн: {'так' if roadmap.fits_deadline else 'ні'}")
    for w in roadmap.warnings:
        lines.append(f"- **Попередження:** {w}")
    lines.append("")

    for st in roadmap.stages:
        lines.append(f"## {st.index + 1}. {st.title} ({st.minutes} хв)")
        if st.objective:
            lines.append(f"**Мета етапу:** {st.objective}")
        if st.why:
            lines.append(f"**Навіщо для вашої цілі:** {st.why}")
        lines.append("")
        for sid in st.sphere_ids:
            sp = graph.spheres.get(sid)
            if sp is None:
                continue
            lines.append(f"### {sp.name}")
            lines.append(sp.description)
            for u in sp.units:
                lines.append(f"- [{u.type}] {u.text} *(стор. {u.page_start}–{u.page_end})*")
                lines.append(f"  > «{u.quote}»")
            lines.append("")
    return "\n".join(lines)
