"""Тести моделі свідчень тесту рівня."""

from __future__ import annotations

from uuid import UUID, uuid4

import networkx as nx
from sqlalchemy.orm import Session

from al.config import MasteryParams, load_config
from al.db.models import Book, DocNode
from al.graph import Chapter, GraphView, SphereInfo
from al.pipeline import create_run
from al.roadmap.mastery import direct_evidence, mastery_levels, prior_level
from al.roadmap.model import Overrides, QuizAnswer

P = MasteryParams()


def _setup(session: Session):
    book = Book(
        title="К", source_path="/x.pdf", source_sha256=f"s-{uuid4()}", format="pdf", language="uk"
    )
    session.add(book)
    session.flush()
    run = create_run(session, book, load_config())
    nodes: list[DocNode] = []
    for level, ordinal, title, parent in ((0, 0, "К", None), (1, 1, "Розділ 1", 0), (2, 2, "Т", 1)):
        n = DocNode(
            run_id=run.id,
            parent_id=nodes[parent].id if parent is not None else None,
            level=level,
            ordinal=ordinal,
            title=title,
            page_start=1,
            page_end=9,
            char_start=0,
            char_end=1,
            path=title,
        )
        session.add(n)
        session.flush()
        nodes.append(n)
    return run, nodes[0], nodes[1], nodes[2]


def _ev(right: int, wrong: int, start: int = 0) -> tuple[frozenset[int], frozenset[int]]:
    """Свідчення з `right` правильних і `wrong` неправильних відповідей (різні індекси)."""
    return (
        frozenset(range(start, start + right)),
        frozenset(range(start + right, start + right + wrong)),
    )


def _chain() -> tuple[GraphView, UUID, UUID, UUID]:
    """A → B → C: A — передумова B, B — передумова C."""
    a, b, c = uuid4(), uuid4(), uuid4()
    spheres = {
        sid: SphereInfo(
            id=sid,
            name=name,
            description=name,
            book_order=i,
            doc_node_id=None,
            unit_count=1,
            words=180,
        )
        for i, (sid, name) in enumerate(((a, "A"), (b, "B"), (c, "C")))
    }
    g = nx.DiGraph()
    g.add_nodes_from(spheres)
    g.add_edges_from([(a, b), (b, c)])
    return GraphView(spheres=spheres, prereq=g), a, b, c


def test_two_direct_correct_known() -> None:
    gv, _a, b, _c = _chain()
    assert mastery_levels(gv, {b: _ev(2, 0)}, Overrides(), P)[b] == "known"


def test_single_correct_review() -> None:
    gv, _a, _b, c = _chain()
    assert mastery_levels(gv, {c: _ev(1, 0)}, Overrides(), P)[c] == "review"


def test_correct_on_child_marks_ancestors_review() -> None:
    gv, a, b, c = _chain()
    levels = mastery_levels(gv, {c: _ev(1, 0)}, Overrides(), P)
    assert levels[a] == "review"
    assert levels[b] == "review"
    # Одне пряме правильне + правильне на сфері-нащадку → known.
    levels = mastery_levels(gv, {b: _ev(1, 0, 0), c: _ev(1, 0, 1)}, Overrides(), P)
    assert levels[b] == "known"
    assert levels[a] == "known"  # покрита двома різними правильними відповідями


def test_direct_wrong_focus_beats_inferred_correct() -> None:
    gv, a, _b, c = _chain()
    levels = mastery_levels(gv, {a: _ev(0, 1), c: _ev(1, 0)}, Overrides(), P)
    assert levels[a] == "focus"


def test_wrong_on_child_marks_untested_prerequisites_focus() -> None:
    """Хибна відповідь поширюється вгору — на передумови, а не на залежні сфери."""
    gv, a, b, c = _chain()
    levels = mastery_levels(gv, {c: _ev(0, 1)}, Overrides(), P)
    assert levels[c] == "focus"
    assert levels[b] == "focus"
    assert levels[a] == "focus"
    # Хибна відповідь на передумову не робить залежні сфери слабким місцем.
    levels = mastery_levels(gv, {a: _ev(0, 1)}, Overrides(), P)
    assert levels[a] == "focus"
    assert b not in levels
    assert c not in levels


def test_prerequisite_with_direct_correct_not_downgraded_to_focus() -> None:
    """Передумова з прямою правильною відповіддю не стає focus через хибну на залежній."""
    gv, a, b, c = _chain()
    levels = mastery_levels(gv, {c: _ev(0, 1), b: _ev(1, 0)}, Overrides(), P)
    assert levels[c] == "focus"
    assert levels[b] == "review"
    # A покрита правильною на B (виведене правильне) і передує хибній на C — без прямих
    # правильних, тож виведене неправильне перемагає виведене правильне.
    assert levels[a] == "focus"


def test_override_known_wins() -> None:
    gv, a, _b, _c = _chain()
    levels = mastery_levels(gv, {a: _ev(0, 2)}, Overrides(known={a}), P)
    assert levels[a] == "known"


def test_override_unknown_caps_at_normal() -> None:
    gv, a, b, _c = _chain()
    levels = mastery_levels(gv, {a: _ev(2, 0, 0), b: _ev(1, 0, 2)}, Overrides(unknown={a, b}), P)
    assert a not in levels
    assert b not in levels
    # focus лишається.
    levels = mastery_levels(gv, {a: _ev(0, 1)}, Overrides(unknown={a}), P)
    assert levels[a] == "focus"


def test_no_evidence_no_levels() -> None:
    gv, *_ = _chain()
    assert mastery_levels(gv, {}, Overrides(), P) == {}


def test_unresolved_anchor_counted(db_session: Session) -> None:
    run, _root, ch, arr = _setup(db_session)
    sid = uuid4()
    gv = GraphView(
        spheres={
            sid: SphereInfo(
                id=sid,
                name="S",
                description="S",
                book_order=0,
                doc_node_id=arr.id,
                unit_count=1,
                words=10,
            )
        },
        prereq=nx.DiGraph([]),
    )
    gv.prereq.add_node(sid)
    answers = [
        QuizAnswer(anchor=f"node:{ch.id}", correct=True),
        QuizAnswer(anchor=f"node:{ch.id}", correct=False),
        QuizAnswer(anchor="toc:v1:99:deadbeef", correct=True),
        QuizAnswer(anchor="сміття", correct=True),
    ]
    direct, unresolved = direct_evidence(db_session, run.id, gv, answers)
    assert unresolved == 2
    assert direct == {sid: (frozenset({0}), frozenset({1}))}


def test_one_answer_on_section_gives_at_most_review() -> None:
    """Одна відповідь на розділ із ланцюжком A→B: обидві сфери лише `review`."""
    gv, a, b, _c = _chain()
    same = (frozenset({0}), frozenset[int]())
    levels = mastery_levels(gv, {a: same, b: same}, Overrides(), P)
    assert levels[a] == "review"
    assert levels[b] == "review"


def test_direct_wrong_prevents_known() -> None:
    gv, a, _b, _c = _chain()
    assert mastery_levels(gv, {a: _ev(2, 1)}, Overrides(), P)[a] == "focus"
    assert mastery_levels(gv, {a: _ev(1, 1)}, Overrides(), P)[a] == "focus"


# --- ADR-0026: розділ книги, самооцінка, відомі розділи ---


def _chapters() -> tuple[GraphView, list[UUID], list[UUID]]:
    """Два розділи по три незалежні сфери (без передумов)."""
    ids = [uuid4() for _ in range(6)]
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
    g.add_nodes_from(spheres)
    ch1, ch2 = Chapter(id=uuid4(), ordinal=1, title="1"), Chapter(id=uuid4(), ordinal=2, title="2")
    chapters = {sid: (ch1 if i < 3 else ch2) for i, sid in enumerate(ids)}
    return GraphView(spheres=spheres, prereq=g, chapters=chapters), ids[:3], ids[3:]


def test_correct_answer_spreads_review_to_its_chapter() -> None:
    gv, first, second = _chapters()
    levels = mastery_levels(gv, {first[0]: _ev(1, 0)}, Overrides(), P)
    assert [levels.get(s) for s in first] == ["review", "review", "review"]
    assert all(s not in levels for s in second)


def test_two_correct_in_chapter_make_it_known() -> None:
    gv, first, _ = _chapters()
    levels = mastery_levels(gv, {first[0]: _ev(1, 0, 0), first[1]: _ev(1, 0, 1)}, Overrides(), P)
    # Кожна з двох протестованих має одну пряму правильну — review; неперевірена — known розділу.
    assert levels[first[0]] == levels[first[1]] == "review"
    assert levels[first[2]] == "known"


def test_wrong_answer_spreads_focus_mixed_chapter_falls_back_to_prior() -> None:
    gv, first, second = _chapters()
    levels = mastery_levels(gv, {second[0]: _ev(0, 1)}, Overrides(), P)
    assert [levels.get(s) for s in second] == ["focus", "focus", "focus"]
    mixed = {first[0]: _ev(1, 0, 0), first[1]: _ev(0, 1, 1)}
    levels = mastery_levels(gv, mixed, Overrides(), P, prior="review")
    assert levels[first[2]] == "review"  # розділ змішаний — береться загальний рівень


def test_claimed_chapter_known_unless_test_contradicts() -> None:
    gv, first, _ = _chapters()
    levels = mastery_levels(gv, {first[0]: _ev(0, 1)}, Overrides(), P, claimed=set(first))
    assert levels[first[0]] == "focus"
    assert levels[first[1]] == levels[first[2]] == "known"


def test_prior_applies_to_untested() -> None:
    gv, first, second = _chapters()
    levels = mastery_levels(gv, {}, Overrides(), P, prior="review")
    assert all(levels[s] == "review" for s in first + second)


def test_prior_level_rules() -> None:
    assert prior_level(0, 0, None, P) == "normal"
    assert prior_level(0, 0, "confident", P) == "review"
    assert prior_level(5, 4, None, P) == "review"  # 80 % з 5
    assert prior_level(4, 4, None, P) == "normal"  # замало відповідей
    assert prior_level(6, 2, "confident", P) == "normal"  # тест спростував самооцінку
    assert prior_level(6, 3, "confident", P) == "review"
    assert prior_level(5, 5, "novice", P) == "review"  # тест сильніший за скромність
