"""Тести детермінованого планування етапів роадмапу."""

from __future__ import annotations

import math
from uuid import uuid4

import networkx as nx
import pytest

from al.config import RoadmapParams
from al.graph import Chapter, GraphView, SphereInfo
from al.roadmap.model import CycleError, Overrides
from al.roadmap.plan import plan
from al.roadmap.timing import sphere_minutes


def _build_demo_graph():
    a, b, c, d, e = uuid4(), uuid4(), uuid4(), uuid4(), uuid4()
    names = {a: "A", b: "B", c: "C", d: "D", e: "E"}
    spheres = {
        sid: SphereInfo(
            id=sid,
            name=names[sid],
            description=names[sid],
            book_order=idx,
            doc_node_id=None,
            unit_count=1,
            words=180,
        )
        for idx, sid in enumerate((a, b, c, d, e))
    }
    g = nx.DiGraph()
    for sid in spheres:
        g.add_node(sid)
    g.add_edge(a, b)
    g.add_edge(b, d)
    g.add_edge(c, d)
    return GraphView(spheres=spheres, prereq=g), (a, b, c, d, e)


def test_plan_layers_known_and_overrides() -> None:
    gv, (a, b, c, d, e) = _build_demo_graph()
    rm = plan(gv, [d], Overrides(known={a}), RoadmapParams())
    # Відмічена A лишається у своєму шарі з позначкою, без хвилин.
    assert [set(st.sphere_ids) for st in rm.stages] == [{a, c}, {b}, {d}]
    assert rm.stages[0].marks.known == [a]
    assert rm.stages[0].minutes == sphere_minutes(gv.spheres[c], RoadmapParams())
    all_ids = {sid for st in rm.stages for sid in st.sphere_ids}
    assert e not in all_ids

    # known={B} не прибирає A автоматично без виведення воронки
    rm2 = plan(gv, [d], Overrides(known={b}), RoadmapParams())
    all_ids2 = {sid for st in rm2.stages for sid in st.sphere_ids}
    assert a in all_ids2

    # extra_edges (D, B) утворює цикл B->D->B
    with pytest.raises(CycleError):
        plan(gv, [d], Overrides(extra_edges={(d, b)}), RoadmapParams())

    # removed_edges (C, D) прибирає C з роадмапу для T={D}
    rm3 = plan(gv, [d], Overrides(removed_edges={(c, d)}), RoadmapParams())
    all_ids3 = {sid for st in rm3.stages for sid in st.sphere_ids}
    assert c not in all_ids3


def test_plan_splits_large_layer_by_max_stage_size() -> None:
    ids = [uuid4() for _ in range(8)]
    spheres = {
        sid: SphereInfo(
            id=sid,
            name=f"S{i}",
            description="",
            book_order=i,
            doc_node_id=None,
            unit_count=1,
            words=180,
        )
        for i, sid in enumerate(ids)
    }
    g = nx.DiGraph()
    for sid in ids:
        g.add_node(sid)
    gv = GraphView(spheres=spheres, prereq=g)

    rm = plan(gv, ids, Overrides(), RoadmapParams(max_stage_size=6))
    assert [len(st.sphere_ids) for st in rm.stages] == [6, 2]
    assert rm.stages[0].sphere_ids == ids[:6]
    assert rm.stages[1].sphere_ids == ids[6:]


def _book_graph():
    """Дві секції дерева: X = [x0, x1, x2], Y = [y0, y1]; хибна передумова x0 → y1."""
    node_x, node_y = uuid4(), uuid4()
    ids = [uuid4() for _ in range(5)]
    x0, x1, x2, y0, y1 = ids
    layout = [(x0, node_x), (x1, node_x), (x2, node_x), (y0, node_y), (y1, node_y)]
    spheres = {
        sid: SphereInfo(
            id=sid,
            name=f"S{idx}",
            description="",
            book_order=idx,
            doc_node_id=node,
            unit_count=1,
            words=180,
        )
        for idx, (sid, node) in enumerate(layout)
    }
    g = nx.DiGraph()
    g.add_nodes_from(spheres)
    g.add_edge(x0, y1)
    return GraphView(spheres=spheres, prereq=g), (x0, x1, x2, y0, y1)


def test_plan_book_ordering_ignores_prereq_edges_and_uses_section() -> None:
    gv, (x0, x1, x2, y0, y1) = _book_graph()
    rm = plan(gv, [y1], Overrides(), RoadmapParams(ordering="book"))
    # Лише попередня сфера тієї самої секції; хибне ребро x0 → y1 не тягне x0.
    assert [sid for st in rm.stages for sid in st.sphere_ids] == [y0, y1]


def test_plan_book_ordering_follows_book_order_across_targets() -> None:
    gv, (x0, x1, x2, y0, y1) = _book_graph()
    rm = plan(gv, [y0, x1], Overrides(known={x0}), RoadmapParams(ordering="book"))
    assert [sid for st in rm.stages for sid in st.todo_ids()] == [x1, y0]


def test_plan_book_ordering_chunks_by_max_stage_size_and_keeps_overrides() -> None:
    gv, (x0, x1, x2, y0, y1) = _book_graph()
    ov = Overrides(extra_edges=[(y0, x2)])
    rm = plan(gv, [x2], ov, RoadmapParams(ordering="book", max_stage_size=2))
    # Авторське ребро y0 → x2 враховано, порядок — топологічний із тай-брейком за книгою.
    assert [st.sphere_ids for st in rm.stages] == [[x0, x1], [y0, x2]]


def test_plan_default_ordering_is_prerequisites() -> None:
    assert RoadmapParams().ordering == "prerequisites"


def _chapter_graph():
    """Три розділи. a1 (розділ 1) залежить від c0 (розділ 3); b0, b1 — розділ 2 без передумов."""
    from al.graph import Chapter

    ch = [
        Chapter(id=uuid4(), ordinal=i, title=t) for i, t in enumerate(("Вступ", "Рядки", "Списки"))
    ]
    a0, a1, b0, b1, c0, c1 = (uuid4() for _ in range(6))
    layout = [(a0, 0), (a1, 0), (b0, 1), (b1, 1), (c0, 2), (c1, 2)]
    spheres = {
        sid: SphereInfo(
            id=sid,
            name=f"S{i}",
            description="",
            book_order=i,
            doc_node_id=None,
            unit_count=1,
            words=180,
        )
        for i, (sid, _c) in enumerate(layout)
    }
    g = nx.DiGraph()
    g.add_nodes_from(spheres)
    g.add_edge(c0, a1)
    g.add_edge(b0, c1)
    chapters = {sid: ch[c] for sid, c in layout}
    return GraphView(spheres=spheres, prereq=g, chapters=chapters), (a0, a1, b0, b1, c0, c1)


def test_plan_groups_stages_by_chapter_and_pulls_prereqs_forward() -> None:
    gv, (a0, a1, b0, b1, c0, c1) = _chapter_graph()
    rm = plan(gv, list(gv.spheres), Overrides(), RoadmapParams())
    # c0 потрібна розділу 1, тож іде в його етап перед a1; c1 лишається у своєму розділі.
    assert [st.sphere_ids for st in rm.stages] == [[a0, c0, a1], [b0, b1], [c1]]
    assert [st.title for st in rm.stages] == ["Вступ", "Рядки", "Списки"]


def test_plan_chapter_stage_split_uses_inner_sphere_titles() -> None:
    gv, (a0, a1, b0, b1, c0, c1) = _chapter_graph()
    rm = plan(gv, list(gv.spheres), Overrides(), RoadmapParams(max_stage_size=2))
    assert [st.title for st in rm.stages] == [
        "S0, S4",
        "S1",
        "Рядки",
        "Списки",
    ]


def test_plan_strips_structural_prefixes_from_stage_titles() -> None:
    gv, (a0, a1, b0, b1, c0, c1) = _chapter_graph()
    gv.chapters[a0] = Chapter(id=gv.chapters[a0].id, ordinal=1, title="Глава 2 Работа с ответной реакцией")
    gv.chapters[a1] = gv.chapters[a0]
    gv.chapters[b0] = Chapter(id=gv.chapters[b0].id, ordinal=2, title="Приложение Реорганизация кода")
    gv.chapters[b1] = gv.chapters[b0]
    gv.chapters[c0] = Chapter(id=gv.chapters[c0].id, ordinal=3, title="Глава 3")
    gv.chapters[c1] = Chapter(id=gv.chapters[c1].id, ordinal=4, title="Модуль числа")
    rm = plan(gv, list(gv.spheres), Overrides(), RoadmapParams(ordering="book"))
    assert [st.title for st in rm.stages] == [
        "Работа с ответной реакцией",
        "Реорганизация кода",
        "S4",
        "Модуль числа",
    ]


def test_plan_without_chapters_keeps_layer_stages() -> None:
    gv, (a0, a1, b0, b1, c0, c1) = _chapter_graph()
    rm = plan(gv, list(gv.spheres), Overrides(), RoadmapParams(group_by_chapter=False))
    assert [st.sphere_ids for st in rm.stages] == [[a0, b0, b1, c0], [a1, c1]]
    assert rm.stages[0].title == "S0, S2"


def test_plan_book_ordering_breaks_stages_at_chapters() -> None:
    gv, (a0, a1, b0, b1, c0, c1) = _chapter_graph()
    rm = plan(gv, list(gv.spheres), Overrides(), RoadmapParams(ordering="book"))
    assert [st.sphere_ids for st in rm.stages] == [[a0, a1], [b0, b1], [c0, c1]]
    assert [st.title for st in rm.stages] == ["Вступ", "Рядки", "Списки"]


def test_plan_levels_change_minutes_and_marks() -> None:
    gv, a, b, _c = _chain_ab()
    base = plan(gv, [b], None, RoadmapParams())
    m = {sid: sphere_minutes(gv.spheres[sid], RoadmapParams()) for sid in (a, b)}
    rm = plan(gv, [b], None, RoadmapParams(), levels={a: "review", b: "focus"})
    assert base.total_minutes == m[a] + m[b]
    assert rm.total_minutes == math.ceil(m[a] * 0.3) + math.ceil(m[b] * 1.5)
    assert [sid for st in rm.stages for sid in st.marks.review] == [a]
    assert [sid for st in rm.stages for sid in st.marks.focus] == [b]
    assert base.stages[0].marks.review == [] and base.stages[0].marks.focus == []


def test_known_level_removed_from_stages() -> None:
    gv, a, b, _c = _chain_ab()
    rm = plan(gv, [b], None, RoadmapParams(), levels={a: "known"})
    assert [sid for st in rm.stages for sid in st.sphere_ids] == [b]


def test_known_mark_stays_in_stages_when_levels_assessed() -> None:
    """Відмітка учня лишається в етапі з позначкою, навіть коли рівні пораховано.

    `mastery_levels` ставить відміченій сфері рівень `known` — це не те саме, що «знає за
    тестом», тож зі шляху вона не випадає (інакше тема зникає після кліку «Знаю»).
    """
    gv, a, b, _c = _chain_ab()
    rm = plan(gv, [b], Overrides(known={a}), RoadmapParams(), levels={a: "known"})
    assert [sid for st in rm.stages for sid in st.sphere_ids] == [a, b]
    assert [sid for st in rm.stages for sid in st.marks.known] == [a]


def test_focus_outside_required_not_added() -> None:
    gv, (a, b, c, d, e) = _build_demo_graph()
    rm = plan(gv, [b], None, RoadmapParams(), levels={e: "focus", d: "focus"})
    ids = {sid for st in rm.stages for sid in st.sphere_ids}
    assert ids == {a, b}


def _chain_ab():
    gv, (a, b, c, _d, _e) = _build_demo_graph()
    return gv, a, b, c


def test_known_mark_keeps_stage_split_stable() -> None:
    """Відмітка «знаю» не перерозподіляє теми між етапами: склад частин розділу той самий."""
    gv, (x0, x1, x2, y0, y1) = _book_graph()
    params = RoadmapParams(ordering="book", max_stage_size=2)
    base = plan(gv, [x2, y1], Overrides(), params)
    marked = plan(gv, [x2, y1], Overrides(known={x1}), params)
    assert [st.sphere_ids for st in marked.stages] == [st.sphere_ids for st in base.stages]
    assert [st.title for st in marked.stages] == [st.title for st in base.stages]
    assert marked.total_minutes < base.total_minutes
