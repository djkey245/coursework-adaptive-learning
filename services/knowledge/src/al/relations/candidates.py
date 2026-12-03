"""Кандидати зв'язків між ОЗ і групи питань для decision-моделі."""

from __future__ import annotations

import re
import uuid
from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations
from typing import Literal

from al.llm.gemini import estimate_decision_tokens
from al.relations.entities import Entity
from al.relations.units import UnitRec

Pair = tuple[uuid.UUID, uuid.UUID]
LinkQ = Literal[
    "explains_ab",
    "explains_ba",
    "precedes_ab",
    "precedes_ba",
    "confusable",
    "contrasts",
    "conflict",
]

_HEADER = "Відповідай лише за тим, що прямо сказано в наведених текстах."

_QUESTIONS: dict[str, str] = {
    "explains_ab": "Чи ОЗ [{i}] є причиною, умовою або механізмом ОЗ [{j}] (відповідає на «чому?» щодо [{j}])? ",
    "explains_ba": "Чи ОЗ [{j}] є причиною, умовою або механізмом ОЗ [{i}] (відповідає на «чому?» щодо [{i}])? ",
    "precedes_ab": "Чи ОЗ [{i}] у часі або в логіці подій передує ОЗ [{j}]? ",
    "precedes_ba": "Чи ОЗ [{j}] у часі або в логіці подій передує ОЗ [{i}]? ",
    "confusable": "Чи ОЗ [{i}] і ОЗ [{j}] — про різні поняття або події (не дублікат), що схожі за назвою, терміном, датою чи структурою і їх легко сплутати? ",
    "contrasts": "Чи ОЗ [{i}] і ОЗ [{j}] показують протилежний стан одного суб'єкта за різних умов? ",
    "conflict": "Чи ОЗ [{i}] і ОЗ [{j}] суперечать одна одній про те саме за тих самих умов (помилка чи різні числа)? ",
}


def question_text(q: LinkQ, i: int, j: int) -> str:
    """Фіксоване формулювання питання про зв'язок між ОЗ `[i]` і `[j]`."""
    return _QUESTIONS[q].format(i=i, j=j).rstrip()


@dataclass
class Job:
    key: str
    units: list[UnitRec]
    questions: list[tuple[Pair, LinkQ, str]]


def job_context(job: Job) -> str:
    """Шапка з правилом відповіді і нумерований (з 1, за `order`) список ОЗ з цитатами."""
    lines = [_HEADER, ""]
    for n, u in enumerate(_sorted(job.units), 1):
        lines.append(f"[{n}] {u.text}\n    Цитата: {u.quote}")
    return "\n".join(lines)


def _sorted(units: list[UnitRec]) -> list[UnitRec]:
    return sorted(units, key=lambda u: (u.order, u.id))


def _norm(a: UnitRec, b: UnitRec) -> Pair:
    x, y = sorted((a, b), key=lambda u: (u.order, u.id))
    return (x.id, y.id)


def candidate_pairs(
    units: list[UnitRec],
    entities: list[Entity],
    neighbours: dict[uuid.UUID, list[uuid.UUID]],
    *,
    window_dist: int = 3,
) -> dict[Pair, set[str]]:
    """Пари-кандидати з джерелами: `entity:<id>`, `window`, `embed`."""
    by_id = {u.id: u for u in units}
    pairs: dict[Pair, set[str]] = defaultdict(set)

    for e in entities:
        if e.generic:
            continue
        members = _sorted([by_id[i] for i in e.unit_ids if i in by_id])
        for a, b in combinations(members, 2):
            pairs[_norm(a, b)].add(f"entity:{e.id}")

    by_window: dict[int, list[UnitRec]] = defaultdict(list)
    for u in _sorted(units):
        by_window[u.window].append(u)
    for members in by_window.values():
        for i, a in enumerate(members):
            for b in members[i + 1 : i + 1 + window_dist]:
                pairs[_norm(a, b)].add("window")

    for src, others in neighbours.items():
        a = by_id.get(src)
        if a is None:
            continue
        for o in others:
            b = by_id.get(o)
            if b is not None and a.sphere_id != b.sphere_id:
                pairs[_norm(a, b)].add("embed")
    return dict(pairs)


_DIGIT_RE = re.compile(r"\d")


def _pair_questions(
    pair: Pair,
    sources: set[str],
    code_precedes: set[Pair],
    by_id: dict[uuid.UUID, UnitRec],
) -> list[tuple[Pair, LinkQ]]:
    ua, ub = by_id[pair[0]], by_id[pair[1]]
    same_type = ua.type == ub.type
    if sources == {"embed"}:
        # Сусіди за ембедингом: confusable лише одного типу; conflict — якщо обидві ОЗ містять числа.
        qs: list[LinkQ] = []
        if same_type:
            qs.append("confusable")
        if _DIGIT_RE.search(ua.text) and _DIGIT_RE.search(ub.text):
            qs.append("conflict")
        return [(pair, q) for q in qs]
    qs = ["explains_ab", "explains_ba"]
    if pair not in code_precedes:
        qs += ["precedes_ab", "precedes_ba"]
    if "embed" in sources and same_type:
        qs.append("confusable")
    qs += ["contrasts", "conflict"]
    return [(pair, q) for q in qs]


def _group_key(pair: Pair, sources: set[str], by_id: dict[uuid.UUID, UnitRec]) -> str:
    ents = sorted(int(s.split(":", 1)[1]) for s in sources if s.startswith("entity:"))
    if ents:
        return f"entity:{ents[0]}"
    window = by_id[pair[0]].window
    if "window" in sources:
        return f"window:{window}"
    return f"embed:{window}"


def _make_job(key: str, units: list[UnitRec], items: list[tuple[Pair, LinkQ]]) -> Job:
    ordered = _sorted(units)
    num = {u.id: n for n, u in enumerate(ordered, 1)}
    questions = [(p, q, question_text(q, num[p[0]], num[p[1]])) for p, q in items]
    return Job(key=key, units=ordered, questions=questions)


def _fits(job: Job, max_questions: int, max_ctx_tokens: int) -> bool:
    if len(job.questions) > max_questions:
        return False
    qs = {f"q_{n}": {"instructions": t} for n, (_, _, t) in enumerate(job.questions)}
    return estimate_decision_tokens(job_context(job), qs) <= max_ctx_tokens


def _split(
    key: str,
    units: list[UnitRec],
    items: list[tuple[Pair, LinkQ]],
    blocks: list[list[UnitRec]],
) -> list[Job]:
    """Групи (i, j): пари всередині блоку i і між блоками i<j; ОЗ — об'єднання блоків."""
    block_of = {u.id: n for n, b in enumerate(blocks) for u in b}
    grouped: dict[tuple[int, int], list[tuple[Pair, LinkQ]]] = defaultdict(list)
    for p, q in items:
        i, j = sorted((block_of[p[0]], block_of[p[1]]))
        grouped[(i, j)].append((p, q))
    jobs = []
    for (i, j), its in sorted(grouped.items()):
        used = {u for p, _ in its for u in p}
        members = [u for u in (blocks[i] if i == j else blocks[i] + blocks[j]) if u.id in used]
        jobs.append(_make_job(f"{key}#{i}-{j}", members, its))
    return jobs


def _ok(jobs: list[Job], max_questions: int, max_ctx_tokens: int) -> bool:
    return all(_fits(j, max_questions, max_ctx_tokens) for j in jobs)


def _split_group(
    key: str,
    units: list[UnitRec],
    items: list[tuple[Pair, LinkQ]],
    max_questions: int,
    max_ctx_tokens: int,
) -> list[Job]:
    ordered = _sorted(units)
    # Спершу за розділами (послідовні ОЗ одного розділу — один блок).
    by_chapter: list[list[UnitRec]] = []
    for u in ordered:
        if by_chapter and by_chapter[-1][0].chapter == u.chapter:
            by_chapter[-1].append(u)
        else:
            by_chapter.append([u])
    if len(by_chapter) > 1:
        jobs = _split(key, units, items, by_chapter)
        if _ok(jobs, max_questions, max_ctx_tokens):
            return jobs

    def by_size(size: int) -> list[Job]:
        blocks = [ordered[k : k + size] for k in range(0, len(ordered), size)]
        return _split(key, units, items, blocks)

    lo, hi = 1, max(1, len(ordered) - 1)
    best = 1
    while lo <= hi:
        mid = (lo + hi) // 2
        if _ok(by_size(mid), max_questions, max_ctx_tokens):
            best, lo = mid, mid + 1
        else:
            hi = mid - 1
    jobs = by_size(best)
    if not _ok(jobs, max_questions, max_ctx_tokens):
        raise ValueError(
            f"Групу {key} неможливо поділити в межах лімітів "
            f"(max_questions={max_questions}, max_ctx_tokens={max_ctx_tokens}): "
            "навіть блоки по одному ОЗ завеликі."
        )
    return jobs


def build_jobs(
    units: list[UnitRec],
    entities: list[Entity],
    pairs: dict[Pair, set[str]],
    code_precedes: set[Pair],
    *,
    max_questions: int = 1000,
    max_ctx_tokens: int = 30000,
) -> list[Job]:
    """Групує пари (кожна — рівно в одну групу) і ділить групи, що перевищують ліміти."""
    by_id = {u.id: u for u in units}
    groups: dict[str, list[Pair]] = defaultdict(list)
    for pair, sources in pairs.items():
        groups[_group_key(pair, sources, by_id)].append(pair)

    jobs: list[Job] = []
    for key in sorted(groups):
        group_pairs = sorted(
            groups[key], key=lambda p: (by_id[p[0]].order, p[0], by_id[p[1]].order, p[1])
        )
        items = [
            it for p in group_pairs for it in _pair_questions(p, pairs[p], code_precedes, by_id)
        ]
        if not items:
            continue
        used = {u for p, _ in items for u in p}
        members = [by_id[u] for u in used]
        job = _make_job(key, members, items)
        if _fits(job, max_questions, max_ctx_tokens):
            jobs.append(job)
        else:
            jobs.extend(_split_group(key, members, items, max_questions, max_ctx_tokens))
    return jobs
