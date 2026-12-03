"""Детерміноване планування етапів роадмапу за топологічними шарами."""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from uuid import UUID, uuid4

import networkx as nx

from al.config import RoadmapParams
from al.graph import GraphView
from al.roadmap.mastery import Level
from al.roadmap.model import CycleError, Marks, Overrides, Roadmap, Stage
from al.roadmap.timing import sphere_minutes


def plan(
    graph: GraphView,
    targets: Iterable[UUID],
    overrides: Overrides | None = None,
    p: RoadmapParams | None = None,
    *,
    run_id: UUID | None = None,
    goal: str = "",
    levels: Mapping[UUID, Level] | None = None,
) -> Roadmap:
    """Будує етапи навчання: Required = ancestors(T ∪ included) ∪ T ∪ included; ToLearn = Required - known - excluded.

    Предки беруться з ребер prerequisite або (ordering="book") з порядку секцій дерева.
    `levels` — рівні сфер за тестом: `known` випадає зі шляху, `review`/`focus` множать
    час сфери й потрапляють у `Stage.marks`; `focus` поза Required не додається.
    Відмічені учнем `overrides.known` лишаються на своєму місці в етапах (`Stage.marks.known`),
    але не рахуються в часі: відмітка не перебудовує етапи й не тягне теми з наступних.
    """
    ov = overrides or Overrides()
    params = p or RoadmapParams()
    lv: Mapping[UUID, Level] = levels or {}

    eff = nx.DiGraph()
    for sid in graph.spheres:
        eff.add_node(sid)
    base_edges = (
        graph.prereq.edges() if params.ordering == "prerequisites" else _section_edges(graph)
    )
    for u, v in base_edges:
        if (u, v) not in ov.removed_edges:
            eff.add_edge(u, v)
    for u, v in ov.extra_edges:
        if u in graph.spheres and v in graph.spheres:
            eff.add_edge(u, v)

    try:
        cycle_edges = nx.find_cycle(eff, orientation="original")
        raise CycleError([u for u, _v, _dir in cycle_edges])
    except nx.NetworkXNoCycle:
        pass

    valid_targets = [sid for sid in targets if sid in graph.spheres]
    seeds = set(valid_targets) | (ov.included & set(graph.spheres))
    required = set(seeds)
    for sid in seeds:
        required.update(nx.ancestors(eff, sid))

    tested_known = {sid for sid, level in lv.items() if level == "known"}
    in_path = required - ov.excluded - tested_known
    done = in_path & ov.known
    sub = eff.subgraph(in_path)

    if params.ordering == "book":
        return _book_roadmap(
            graph, sub, params, lv, done, run_id=run_id, goal=goal, targets=valid_targets
        )

    if params.group_by_chapter and graph.chapters:
        stages = _chapter_stages(graph, sub, params, lv, done)
    else:
        stages = _layer_stages(graph, sub, params, lv, done)

    total_minutes = sum(st.minutes for st in stages)
    return Roadmap(
        run_id=run_id or uuid4(),
        goal=goal,
        targets=valid_targets,
        stages=stages,
        total_minutes=total_minutes,
    )


def _section_edges(graph: GraphView) -> list[tuple[UUID, UUID]]:
    """Ланцюжок за порядком книги всередині кожної секції дерева (`doc_node_id`)."""
    by_node: dict[UUID, list[UUID]] = {}
    for sid, info in graph.spheres.items():
        if info.doc_node_id is not None:
            by_node.setdefault(info.doc_node_id, []).append(sid)
    edges: list[tuple[UUID, UUID]] = []
    for ids in by_node.values():
        ids.sort(key=lambda sid: graph.spheres[sid].book_order)
        edges.extend(zip(ids, ids[1:], strict=False))
    return edges


def _book_roadmap(
    graph: GraphView,
    sub: nx.DiGraph,
    params: RoadmapParams,
    lv: Mapping[UUID, Level],
    done: set[UUID],
    *,
    run_id: UUID | None,
    goal: str,
    targets: list[UUID],
) -> Roadmap:
    """Лінійний шлях: топологічний порядок із тай-брейком за книгою, етапи по max_stage_size."""
    ordered = list(
        nx.lexicographical_topological_sort(sub, key=lambda sid: graph.spheres[sid].book_order)
    )
    if params.group_by_chapter and graph.chapters:
        groups = _runs(ordered, lambda sid: _chapter_key(graph, sid))
    else:
        groups = [(None, ordered)]
    stages = _make_stages(graph, groups, params, lv, done)
    return Roadmap(
        run_id=run_id or uuid4(),
        goal=goal,
        targets=targets,
        stages=stages,
        total_minutes=sum(st.minutes for st in stages),
    )


_NO_CHAPTER = 1 << 30


def _chapter_key(graph: GraphView, sid: UUID) -> int:
    ch = graph.chapters.get(sid)
    return ch.ordinal if ch is not None else _NO_CHAPTER


def _layer_stages(
    graph: GraphView,
    sub: nx.DiGraph,
    params: RoadmapParams,
    lv: Mapping[UUID, Level],
    done: set[UUID],
) -> list[Stage]:
    """Етапи за топологічними шарами (тай-брейк за книгою), без урахування розділів."""
    layers: dict[int, list[UUID]] = {}
    depth_map: dict[UUID, int] = {}
    for node in nx.topological_sort(sub):
        preds = list(sub.predecessors(node))
        d = 0 if not preds else max(depth_map[pr] + 1 for pr in preds)
        depth_map[node] = d
        layers.setdefault(d, []).append(node)
    groups = [
        (None, sorted(layers[i], key=lambda sid: graph.spheres[sid].book_order))
        for i in sorted(layers)
    ]
    return _make_stages(graph, groups, params, lv, done)


def _chapter_stages(
    graph: GraphView,
    sub: nx.DiGraph,
    params: RoadmapParams,
    lv: Mapping[UUID, Level],
    done: set[UUID],
) -> list[Stage]:
    """Етапи за розділами книги.

    Розділ теми для планування — найраніший серед її власного й розділів тем, що від неї
    залежать: передумова з пізнішого розділу стає перед розділом, якому вона потрібна.
    Порядок — топологічний з ключем (розділ, порядок у книзі).
    """
    eff: dict[UUID, int] = {}
    for node in reversed(list(nx.topological_sort(sub))):
        k = _chapter_key(graph, node)
        for succ in sub.successors(node):
            k = min(k, eff[succ])
        eff[node] = k
    ordered = list(
        nx.lexicographical_topological_sort(
            sub, key=lambda sid: (eff[sid], graph.spheres[sid].book_order)
        )
    )
    return _make_stages(graph, _runs(ordered, lambda sid: eff[sid]), params, lv, done)


def _runs(ordered: list[UUID], key) -> list[tuple[int | None, list[UUID]]]:
    """Розбиває послідовність на суцільні відрізки з однаковим ключем."""
    groups: list[tuple[int | None, list[UUID]]] = []
    for sid in ordered:
        k = key(sid)
        if groups and groups[-1][0] == k:
            groups[-1][1].append(sid)
        else:
            groups.append((k, [sid]))
    return groups


def _minutes(graph: GraphView, sid: UUID, params: RoadmapParams, lv: Mapping[UUID, Level]) -> int:
    """Час сфери з поправкою на рівень: повторення коротше, слабке місце довше."""
    base = sphere_minutes(graph.spheres[sid], params)
    level = lv.get(sid)
    if level == "review":
        return math.ceil(base * params.mastery.review_factor)
    if level == "focus":
        return math.ceil(base * params.mastery.focus_factor)
    return base


def _make_stages(
    graph: GraphView,
    groups: list[tuple[int | None, list[UUID]]],
    params: RoadmapParams,
    lv: Mapping[UUID, Level],
    done: set[UUID],
) -> list[Stage]:
    """Ділить групи на етапи по max_stage_size; етап групи-розділу отримує назву розділу.

    Сфери з `done` (учень знає) стоять у своєму етапі, але не додають хвилин.
    """
    titles = {ch.ordinal: ch.title for ch in graph.chapters.values()}
    max_size = max(1, params.max_stage_size)
    stages: list[Stage] = []
    for key, ids in groups:
        parts = [ids[i : i + max_size] for i in range(0, len(ids), max_size)]
        for n, chunk_ids in enumerate(parts, start=1):
            idx = len(stages)
            base = titles.get(key) if key is not None else None
            if base is None:
                title = f"Етап {idx + 1}"
            elif len(parts) > 1:
                title = f"{base} · частина {n}"
            else:
                title = base
            stages.append(
                Stage(
                    index=idx,
                    sphere_ids=chunk_ids,
                    minutes=sum(
                        _minutes(graph, sid, params, lv) for sid in chunk_ids if sid not in done
                    ),
                    title=title,
                    marks=Marks(
                        review=[sid for sid in chunk_ids if lv.get(sid) == "review"],
                        focus=[sid for sid in chunk_ids if lv.get(sid) == "focus"],
                        known=[sid for sid in chunk_ids if sid in done],
                    ),
                )
            )
    return stages
