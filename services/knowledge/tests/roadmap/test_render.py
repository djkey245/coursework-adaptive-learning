"""Тести оформлення роадмапу (render)."""

from __future__ import annotations

from uuid import uuid4

import networkx as nx

from al.graph import GraphView, SphereInfo
from al.llm.fakes import FakeGenerative
from al.roadmap.model import FunnelAnswers, Roadmap, Stage
from al.roadmap.render import RoadmapRenderOut, StageRenderOut, render


def test_render_keeps_sphere_ids_and_calls_once() -> None:
    sid = uuid4()
    gv = GraphView(
        spheres={
            sid: SphereInfo(
                id=sid,
                name="Хмельниччина",
                description="Війна 1648",
                book_order=0,
                doc_node_id=None,
                unit_count=1,
                words=180,
            )
        },
        prereq=nx.DiGraph([(sid, sid)]) if False else nx.DiGraph(),
    )
    gv.prereq.add_node(sid)
    rm = Roadmap(
        run_id=uuid4(),
        goal="Зрозуміти 1648 рік",
        targets=[sid],
        stages=[Stage(index=0, sphere_ids=[sid], minutes=10)],
        total_minutes=10,
    )
    answers = FunnelAnswers(goal="Зрозуміти 1648 рік", hours_per_week=3.0)

    fake_gen = FakeGenerative(
        {
            "roadmap_writer": lambda _p: RoadmapRenderOut(
                stages=[
                    StageRenderOut(
                        index=0,
                        title="Основи Хмельниччини",
                        objective="Розібрати передумови повстання",
                        why="Це пряма основа вашої цілі",
                    )
                ]
            )
        }
    )

    class _GenWrap:
        def generate(self, prompt, schema, *, model, meta, thinking=None):
            return fake_gen.generate(prompt, schema, model=model, meta=meta).value

    out = render(rm, gv, answers, _GenWrap(), "gemini-4-hydrogen")  # type: ignore[arg-type]
    assert len(fake_gen.calls) == 1
    assert out.stages[0].sphere_ids == [sid]
    assert out.stages[0].title == "Основи Хмельниччини"


def test_render_passes_mastery_summary_to_prompt() -> None:
    from al.roadmap.model import Mastery

    sid, other = uuid4(), uuid4()
    info = lambda i, name: SphereInfo(  # noqa: E731
        id=i, name=name, description=name, book_order=0, doc_node_id=None, unit_count=1, words=10
    )
    gv = GraphView(
        spheres={sid: info(sid, "Масиви"), other: info(other, "Хеші")}, prereq=nx.DiGraph()
    )
    prompts: list[str] = []

    def writer(p: str) -> RoadmapRenderOut:
        prompts.append(p)
        return RoadmapRenderOut(stages=[])

    fake = FakeGenerative({"roadmap_writer": writer})

    class _Gen:
        def generate(self, prompt, schema, *, model, meta, thinking=None):
            return fake.generate(prompt, schema, model=model, meta=meta).value

    base = Roadmap(
        run_id=uuid4(),
        goal="g",
        targets=[sid],
        stages=[Stage(index=0, sphere_ids=[sid], minutes=5)],
        total_minutes=5,
    )
    answers = FunnelAnswers(goal="g", hours_per_week=1.0)
    render(base, gv, answers, _Gen(), "m")  # type: ignore[arg-type]
    assert "тест рівня не проходився" in prompts[-1]

    tested = base.model_copy(update={"mastery": Mastery(known=[other], focus=[sid], answered=2)})
    render(tested, gv, answers, _Gen(), "m")  # type: ignore[arg-type]
    assert "Добре знає: Хеші; варто підтягнути: Масиви" in prompts[-1]
