"""Метрики зв'язків між ОЗ (експеримент 11): точність, межа Вілсона, поріг, ECE, покриття.

Ймовірності напрямлених типів (`explains`, `precedes`) мають два ключі — по одному на
напрям. У задачах розмітки це `<тип>_AB` / `<тип>_BA` (A, B — порядок задачі), у файлі
зв'язків — `<тип>_ab` / `<тип>_ba`. Кожен напрям — окреме передбачення.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

DIRECTED = ("explains", "precedes")
UNDIRECTED = ("confusable", "contrasts", "conflict")
TYPES = DIRECTED + UNDIRECTED

# Сітка порогів 0.50–0.95 з кроком 0.05.
THRESHOLD_GRID: tuple[float, ...] = tuple(round(0.5 + 0.05 * i, 2) for i in range(10))


def wilson_lower(k: int, n: int, z: float = 1.96) -> float:
    """Нижня межа інтервалу Вілсона для частки k/n (0.0, якщо n = 0)."""
    if n <= 0:
        return 0.0
    p = k / n
    denom = 1 + z * z / n
    center = p + z * z / (2 * n)
    margin = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, (center - margin) / denom)


def pick_threshold(
    ps: list[float], ys: list[bool], target: float = 0.9, min_n: int = 20
) -> float | None:
    """Найменший поріг із сітки, на якому точність ≥ target при ≥ min_n прийнятих; інакше None."""
    for t in THRESHOLD_GRID:
        acc = [y for p, y in zip(ps, ys, strict=True) if p >= t]
        if len(acc) >= min_n and sum(acc) / len(acc) >= target:
            return t
    return None


def ece(ps: Sequence[float], ys: Sequence[bool], bins: int = 10) -> float:
    """Expected calibration error на `bins` рівних кошиках p (останній включає 1.0)."""
    if not ps:
        return 0.0
    total = 0.0
    for b in range(bins):
        idx = [
            i
            for i, p in enumerate(ps)
            if b / bins <= p < (b + 1) / bins or (b == bins - 1 and p == 1.0)
        ]
        if idx:
            conf = sum(ps[i] for i in idx) / len(idx)
            acc = sum(bool(ys[i]) for i in idx) / len(idx)
            total += len(idx) / len(ps) * abs(conf - acc)
    return total


@dataclass(frozen=True)
class PR:
    tp: int
    accepted: int
    positives: int

    @property
    def precision(self) -> float | None:
        return self.tp / self.accepted if self.accepted else None

    @property
    def recall(self) -> float | None:
        return self.tp / self.positives if self.positives else None


def precision_recall(ps: Sequence[float], ys: Sequence[bool], t: float) -> PR:
    """Точність серед прийнятих (p ≥ t) і повнота серед позитивів."""
    tp = sum(1 for p, y in zip(ps, ys, strict=True) if p >= t and y)
    accepted = sum(1 for p in ps if p >= t)
    return PR(tp=tp, accepted=accepted, positives=sum(1 for y in ys if y))


def _norm(value: object) -> str:
    return str(value or "").strip().replace("→", "->")


def label_items(
    type_: str, p_task: Mapping[str, float], label: Mapping
) -> list[tuple[float, bool]]:
    """Пари (p, позитив?) одного типу для розмічених A/B.

    Напрямлені: `A->B` — позитив для `<тип>_AB`, `B->A` — для `<тип>_BA`; `none` — обидва
    негативи; `unknown` (у precedes) виключається зі знаменника. Напрям без p (модель не
    питали) пропускається. Ненапрямлені: позитив — `yes`.
    """
    value = _norm(label.get(type_))
    if type_ in DIRECTED:
        if value == "unknown":
            return []
        out = []
        for suffix, arrow in (("AB", "A->B"), ("BA", "B->A")):
            p = p_task.get(f"{type_}_{suffix}")
            if p is not None:
                out.append((float(p), value == arrow))
        return out
    p = p_task.get(type_)
    return [] if p is None else [(float(p), value == "yes")]


def accepted_types(p: Mapping[str, float], thresholds: Mapping[str, float | None]) -> set[str]:
    """Типи зв'язку (ключі файлу зв'язків), чий p ≥ порогу; тип з порогом None не приймається."""
    out = set()
    for type_, t in thresholds.items():
        if t is None:
            continue
        keys = (f"{type_}_ab", f"{type_}_ba") if type_ in DIRECTED else (type_,)
        if any(p.get(k) is not None and p[k] >= t for k in keys):
            out.add(type_)
    return out


def coverage(edges: Iterable[tuple[str, str]], units: Sequence[str]) -> tuple[float, float, int]:
    """(зв'язків на ОЗ, частка ОЗ хоча б з одним зв'язком, кількість таких ОЗ).

    Зв'язків на ОЗ — кінці зв'язків, що припадають на ОЗ зі списку, поділені на число ОЗ.
    """
    known = set(units)
    if not known:
        return 0.0, 0.0, 0
    ends = 0
    touched: set[str] = set()
    for a, b in edges:
        for u in (a, b):
            if u in known:
                ends += 1
                touched.add(u)
    return ends / len(known), len(touched) / len(known), len(touched)


def agreement(a: Sequence, b: Sequence) -> float | None:
    """Частка збігів двох рівних за довжиною послідовностей міток (None, якщо порожні)."""
    if not a:
        return None
    return sum(x == y for x, y in zip(a, b, strict=True)) / len(a)
