"""Модель свідчень тесту рівня: з відповідей на розділи книги — рівень кожної сфери."""

from __future__ import annotations

from collections.abc import Mapping, Set
from typing import Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from al.config import MasteryParams
from al.db.models import DocNode
from al.graph import GraphView
from al.quiz.resolve import node_spheres, resolve_anchor
from al.roadmap.model import Overrides, QuizAnswer

Level = Literal["known", "review", "normal", "focus"]
SelfLevel = Literal["novice", "some", "confident"]

# Скільки назв сфер іде у резюме для промпту.
SUMMARY_NAMES = 5


# Прямі свідчення сфери: індекси відповідей (правильних, неправильних) на її розділ.
Evidence = tuple[frozenset[int], frozenset[int]]


def direct_evidence(
    session: Session, run_id: UUID, graph: GraphView, answers: list[QuizAnswer]
) -> tuple[dict[UUID, Evidence], int]:
    """Прямі свідчення сфер: відповідь на розділ зараховується сферам його піддерева.

    Повертає `{сфера: (індекси правильних відповідей, індекси неправильних)}` і кількість
    відповідей, чий якір не вдалося прив'язати до вузла дерева запуску (`unresolved`).
    Індекси (а не лічильники) потрібні, щоб одну відповідь не рахувати двічі.
    """
    nodes = {n.id: n for n in session.scalars(select(DocNode).where(DocNode.run_id == run_id))}
    right: dict[UUID, set[int]] = {}
    wrong: dict[UUID, set[int]] = {}
    unresolved = 0
    for idx, ans in enumerate(answers):
        node_id = resolve_anchor(session, run_id, ans.anchor)
        if node_id is None:
            unresolved += 1
            continue
        for sid in node_spheres(graph, nodes, node_id):
            (right if ans.correct else wrong).setdefault(sid, set()).add(idx)
    return {
        sid: (frozenset(right.get(sid, ())), frozenset(wrong.get(sid, ())))
        for sid in right.keys() | wrong.keys()
    }, unresolved


def claimed_spheres(
    session: Session, run_id: UUID, graph: GraphView, anchors: list[str]
) -> set[UUID]:
    """Сфери розділів, які учень сам назвав відомими (якорі `node:`/`toc:` зі змісту книги)."""
    if not anchors:
        return set()
    nodes = {n.id: n for n in session.scalars(select(DocNode).where(DocNode.run_id == run_id))}
    result: set[UUID] = set()
    for anchor in anchors:
        node_id = resolve_anchor(session, run_id, anchor)
        if node_id is not None:
            result |= node_spheres(graph, nodes, node_id)
    return result


def prior_level(
    answered: int, correct: int, self_level: SelfLevel | None, p: MasteryParams
) -> Level:
    """Рівень тем, яких тест не зачепив: за самооцінкою учня й часткою правильних відповідей.

    `review` — коли учень відповів правильно на більшість питань (не менше `prior_min_answers`)
    або назвав себе впевненим і тест цього не спростував; інакше `normal`.
    """
    acc = correct / answered if answered else None
    if acc is not None and answered >= p.prior_min_answers and acc >= p.prior_review_accuracy:
        return "review"
    if self_level == "confident" and (acc is None or acc >= p.confident_min_accuracy):
        return "review"
    return "normal"


def mastery_levels(
    graph: GraphView,
    direct: Mapping[UUID, Evidence],
    overrides: Overrides,
    p: MasteryParams,
    *,
    claimed: Set[UUID] = frozenset(),
    prior: Level = "normal",
) -> dict[UUID, Level]:
    """Рівень кожної сфери, яку зачепив тест чи явна дія учня; решта — `normal` (у мапі відсутні).

    `direct[sid]` — індекси правильних і неправильних відповідей прямо на розділ сфери.
    Виведене правильне: сфера — передумова сфери з прямим правильним. Виведене неправильне:
    сфера — передумова (напряму чи через ланцюжок) сфери з прямим неправильним і сама не має
    прямих правильних. Залежні від сфери з хибною відповіддю сфери тест не зачіпає.
    `known` — щонайменше `known_min_correct` РІЗНИХ правильних відповідей, що покривають сферу
    (на її розділ або на сферу-нащадка), і жодної прямої неправильної.

    Сфери без прямих і виведених свідчень (ADR-0026):
    1. `claimed` — розділи, які учень назвав відомими: `known`, якщо тест не дав там хибної.
    2. Свідчення розділу книги (вузол першого рівня): лише правильні відповіді в розділі —
       `review`, щонайменше `known_min_correct` — `known`; лише хибні — `focus`.
    3. Інакше — `prior`: рівень за самооцінкою й загальною часткою правильних.
    """
    wrong = {sid for sid, (_r, w) in direct.items() if w}
    # Передумови сфер із прямою хибною відповіддю — кандидати на виведене неправильне.
    inferred_wrong = graph.ancestors(wrong) if wrong else set()
    covering: dict[UUID, set[int]] = {}
    for sid, (r, _w) in direct.items():
        if not r:
            continue
        for sub in (sid, *graph.ancestors([sid])):
            covering.setdefault(sub, set()).update(r)
    # Свідчення розділів книги: індекси відповідей на будь-яку сферу розділу.
    ch_right: dict[UUID, set[int]] = {}
    ch_wrong: dict[UUID, set[int]] = {}
    for sid, (r, w) in direct.items():
        ch = graph.chapters.get(sid)
        if ch is None:
            continue
        ch_right.setdefault(ch.id, set()).update(r)
        ch_wrong.setdefault(ch.id, set()).update(w)

    levels: dict[UUID, Level] = {}
    for sid in graph.spheres:
        r, w = direct.get(sid, (frozenset(), frozenset()))
        level: Level = "normal"
        if w:
            level = "focus"
        elif len(covering.get(sid, ())) >= p.known_min_correct:
            level = "known"
        elif r:
            level = "review"
        elif sid in inferred_wrong:
            level = "focus"
        elif sid in covering:
            level = "review"
        elif sid in claimed:
            level = "known"
        else:
            level = _chapter_level(graph, sid, ch_right, ch_wrong, p) or prior
        if sid in claimed and level == "review":
            level = "known"

        if sid in overrides.known:
            level = "known"
        elif sid in overrides.unknown and level in ("known", "review"):
            level = "normal"
        if level != "normal":
            levels[sid] = level
    return levels


def _chapter_level(
    graph: GraphView,
    sid: UUID,
    right: Mapping[UUID, set[int]],
    wrong: Mapping[UUID, set[int]],
    p: MasteryParams,
) -> Level | None:
    """Рівень сфери за відповідями на інші сфери її розділу; `None` — свідчень нема чи вони змішані."""
    ch = graph.chapters.get(sid)
    if ch is None:
        return None
    r, w = right.get(ch.id, set()), wrong.get(ch.id, set())
    if w and not r:
        return "focus"
    if r and not w:
        return "known" if len(r) >= p.known_min_correct else "review"
    return None


def summary_text(graph: GraphView, known: list[UUID], focus: list[UUID], *, answered: bool) -> str:
    """Резюме для промпту `roadmap_render@v2`: до 5 назв сфер у кожній групі."""
    if not answered:
        return "тест рівня не проходився"

    def names(ids: list[UUID]) -> str:
        found = [graph.spheres[s].name for s in ids if s in graph.spheres]
        return ", ".join(found[:SUMMARY_NAMES]) or "—"

    return f"Добре знає: {names(known)}; варто підтягнути: {names(focus)}"
