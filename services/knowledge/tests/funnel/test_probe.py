"""Тести KST-логіки вибору проб воронки."""

from __future__ import annotations

from uuid import uuid4

import networkx as nx

from al.funnel.probe import ProbeState, apply_answer, next_probe
from al.graph import GraphView, SphereInfo


def _make_gv(names: list[str], edges: list[tuple[int, int]]):
    ids = [uuid4() for _ in names]
    spheres = {
        sid: SphereInfo(
            id=sid,
            name=nm,
            description="",
            book_order=i,
            doc_node_id=None,
            unit_count=1,
            words=100,
        )
        for i, (sid, nm) in enumerate(zip(ids, names, strict=True))
    }
    g = nx.DiGraph()
    for sid in ids:
        g.add_node(sid)
    for u, v in edges:
        g.add_edge(ids[u], ids[v])
    return GraphView(spheres=spheres, prereq=g), ids


def test_probe_chain_correct_and_wrong() -> None:
    # A->B->C->D, T={D}
    gv, (a, b, c, d) = _make_gv(["A", "B", "C", "D"], [(0, 1), (1, 2), (2, 3)])
    st = ProbeState()
    first = next_probe(gv, [d], st, max_questions=10)
    assert first == c

    # Відповідь «так» -> відомі A, B, C; питань більше немає
    st_yes = apply_answer(gv, st, c, correct=True)
    assert st_yes.known == {a, b, c}
    assert next_probe(gv, [d], st_yes, max_questions=10) is None

    # Відповідь «ні» -> далі B, потім A
    st_no = apply_answer(gv, st, c, correct=False)
    assert next_probe(gv, [d], st_no, max_questions=10) == b
    st_no2 = apply_answer(gv, st_no, b, correct=False)
    assert next_probe(gv, [d], st_no2, max_questions=10) == a


def test_probe_two_branches_tie_break_and_max_questions() -> None:
    # A->C->E, B->D->E з book_order A=0, B=1, C=2, D=3, E=4, T={E}
    gv, (a, b, c, d, e) = _make_gv(["A", "B", "C", "D", "E"], [(0, 2), (2, 4), (1, 3), (3, 4)])
    st = ProbeState()
    assert next_probe(gv, [e], st, max_questions=10) == d
    st = apply_answer(gv, st, d, correct=False)
    assert next_probe(gv, [e], st, max_questions=10) == c
    st = apply_answer(gv, st, c, correct=True)
    assert st.known == {a, c}
    assert next_probe(gv, [e], st, max_questions=10) == b

    # max_questions=2 зупиняє після 2 питань
    assert next_probe(gv, [e], st, max_questions=2) is None
