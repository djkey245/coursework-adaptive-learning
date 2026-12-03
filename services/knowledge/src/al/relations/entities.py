"""Сутності ОЗ: схема відповіді моделі, перевірка згадки, групування, злиття."""

from __future__ import annotations

import re
import unicodedata
import uuid
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel

from al.relations.units import UnitRec

EntityKind = Literal["person", "org", "place", "event", "document", "period", "concept", "code"]


class Mention(BaseModel):
    surface: str
    name: str
    kind: EntityKind


class UnitMentions(BaseModel):
    # Номер ОЗ у промпті, від 1.
    unit: int
    mentions: list[Mention]


class MentionsOut(BaseModel):
    units: list[UnitMentions]


_APOSTROPHES = str.maketrans({"’": "'", "ʼ": "'"})
_QUOTES = str.maketrans({"«": '"', "»": '"', "“": '"', "”": '"', "„": '"'})
_SPACES = re.compile(r"\s+")


def norm_text(s: str) -> str:
    """Нижній регістр, NFC, уніфіковані апострофи й лапки, один пробіл."""
    s = unicodedata.normalize("NFC", s).lower()
    s = s.translate(_APOSTROPHES).translate(_QUOTES)
    return _SPACES.sub(" ", s).strip()


def surface_in_unit(surface: str, unit: UnitRec) -> bool:
    """Чи дослівно (з точністю до нормалізації) згадка стоїть у тексті ОЗ."""
    needle = norm_text(surface)
    return bool(needle) and needle in norm_text(unit.text)


def windows_of(units: list[UnitRec]) -> list[list[UnitRec]]:
    """ОЗ за вікнами екстракції: вікна за зростанням, порядок ОЗ у вікні збережено."""
    by_win: dict[int, list[UnitRec]] = {}
    for u in units:
        by_win.setdefault(u.window, []).append(u)
    return [by_win[w] for w in sorted(by_win)]


def units_block(win: list[UnitRec]) -> str:
    """Нумерований (від 1) перелік ОЗ вікна для промпту витягу."""
    return "\n".join(f"{n}. {u.text} — {u.quote}" for n, u in enumerate(win, 1))


def collect_mentions(
    win: list[UnitRec], out: MentionsOut
) -> tuple[dict[uuid.UUID, list[Mention]], list[dict[str, object]]]:
    """Відповідь моделі для вікна → прийняті згадки за ОЗ і відкинуті з причиною.

    Відкидає номер ОЗ поза вікном (`bad_unit`), порожню назву (`empty_name`) і поверхню,
    якої дослівно немає в тексті ОЗ (`surface_not_found`). Дублікат
    `(norm_text(name), kind, norm_text(surface))` в одній ОЗ лишається один раз; номер ОЗ,
    повторений у відповіді, додає згадки до тієї самої ОЗ.
    """
    accepted: dict[uuid.UUID, list[Mention]] = {}
    rejected: list[dict[str, object]] = []
    seen: set[tuple[uuid.UUID, str, str, str]] = set()
    for entry in out.units:
        if not 1 <= entry.unit <= len(win):
            rejected.extend(
                {"unit": entry.unit, "surface": m.surface, "reason": "bad_unit"}
                for m in entry.mentions
            )
            continue
        unit = win[entry.unit - 1]
        for m in entry.mentions:
            reason = None
            if not norm_text(m.name):
                reason = "empty_name"
            elif not surface_in_unit(m.surface, unit):
                reason = "surface_not_found"
            if reason is not None:
                rejected.append({"unit": entry.unit, "surface": m.surface, "reason": reason})
                continue
            key = (unit.id, norm_text(m.name), m.kind, norm_text(m.surface))
            if key in seen:
                continue
            seen.add(key)
            accepted.setdefault(unit.id, []).append(m)
    return accepted, rejected


@dataclass
class Entity:
    id: int
    name: str
    kind: EntityKind
    unit_ids: set[uuid.UUID] = field(default_factory=set)
    generic: bool = False
    # Кількість пар (сутність, ОЗ) за kind; після злиття — сума по членах групи, тож
    # сума значень може перевищувати len(unit_ids) (ОЗ, спільна для двох аліасів, рахується двічі).
    kinds: dict[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.kinds and self.unit_ids:
            self.kinds = {self.kind: len(self.unit_ids)}


def mixed_person(e: Entity) -> bool:
    """Чи розподіл kind містить `person` і ще хоча б один інший kind."""
    return "person" in e.kinds and len(e.kinds) > 1


def group_mentions(found: dict[uuid.UUID, list[Mention]]) -> list[Entity]:
    """Групує згадки за `(kind, norm_text(name))`; id — за порядком першої появи."""
    by_key: dict[tuple[str, str], Entity] = {}
    for unit_id, mentions in found.items():
        for m in mentions:
            key = (m.kind, norm_text(m.name))
            ent = by_key.get(key)
            if ent is None:
                ent = Entity(id=len(by_key), name=m.name, kind=m.kind)
                by_key[key] = ent
            ent.unit_ids.add(unit_id)
    for ent in by_key.values():
        ent.kinds = {ent.kind: len(ent.unit_ids)}
    return list(by_key.values())


def mark_generic(entities: list[Entity], n_units: int, max_share: float = 0.05) -> None:
    """Сутність, що трапляється у частці ОЗ вище `max_share`, — надто загальна."""
    for e in entities:
        e.generic = len(e.unit_ids) > max_share * n_units


def merge_roots(ids: list[int], same: list[tuple[int, int]]) -> dict[int, int]:
    """Union-find за парами: id → корінь групи (найменший id групи); невідомі id ігнорує.

    Спільне для `apply_merges` і кроку `entities` (відображення згадок на злиті сутності).
    """
    parent = {i: i for i in ids}

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b in same:
        if a not in parent or b not in parent:
            continue
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)
    return {i: find(i) for i in ids}


def apply_merges(entities: list[Entity], same: list[tuple[int, int]]) -> list[Entity]:
    """Union-find за парами id; пари з невідомим id ігнорує. Пари різних `kind` зливає.

    Злита сутність має найменший id групи; назва — з найбільшої за кількістю
    ОЗ сутності групи (за рівності — з меншим id). Якщо злита сутність — `person`,
    спершу береться назва з найбільшою кількістю слів, щоб повне ім'я перемагало
    коротку форму («Богдан Хмельницький», а не «Хмельницький»). `kind` — за більшістю згадок
    (за рівності — kind сутності з найменшим id серед рівних); `kinds` — сума розподілів
    (кількість пар (сутність, ОЗ) за kind; сума може перевищувати len(unit_ids)).
    """
    roots = merge_roots([e.id for e in entities], same)
    groups: dict[int, list[Entity]] = {}
    for e in entities:
        groups.setdefault(roots[e.id], []).append(e)

    result: list[Entity] = []
    for root, members in groups.items():
        kinds: dict[str, int] = {}
        for m in members:
            for k, n in m.kinds.items():
                kinds[k] = kinds.get(k, 0) + n
        by_min_id = sorted(members, key=lambda e: e.id)
        top = max(kinds.values(), default=0)
        kind = next((m.kind for m in by_min_id if kinds.get(m.kind, 0) == top), by_min_id[0].kind)
        if kind == "person":
            best = min(members, key=lambda e: (-len(e.name.split()), -len(e.unit_ids), e.id))
        else:
            best = min(members, key=lambda e: (-len(e.unit_ids), e.id))
        result.append(
            Entity(
                id=root,
                name=best.name,
                kind=kind,  # type: ignore[arg-type]
                unit_ids=set().union(*(e.unit_ids for e in members)),
                generic=any(e.generic for e in members),
                kinds=kinds,
            )
        )
    result.sort(key=lambda e: e.id)
    return result
