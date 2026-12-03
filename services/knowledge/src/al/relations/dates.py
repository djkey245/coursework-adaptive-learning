"""Явні дати в тексті ОЗ і хронологічний ланцюжок фактів."""

from __future__ import annotations

import re
import uuid

from al.relations.units import UnitRec

# Рік, місяць (0 — невідомо), день (0 — невідомо).
DateKey = tuple[int, int, int]

_YEAR = r"(?<!\d)(1\d{3}|20\d{2})(?!\d)"

# Основи українських місяців (називний, родовий і місцевий відмінки).
_UA_MONTHS: list[tuple[str, int]] = [
    ("січн", 1),
    ("лют", 2),
    ("берез", 3),
    ("квіт", 4),
    ("трав", 5),
    ("червн", 6),
    ("лип", 7),
    ("серп", 8),
    ("верес", 9),
    ("жовт", 10),
    ("листопад", 11),
    ("груд", 12),
]
_EN_MONTHS: list[tuple[str, int]] = [
    ("january", 1),
    ("february", 2),
    ("march", 3),
    ("april", 4),
    ("may", 5),
    ("june", 6),
    ("july", 7),
    ("august", 8),
    ("september", 9),
    ("october", 10),
    ("november", 11),
    ("december", 12),
]
_EN_ABBR = {name[:3]: num for name, num in _EN_MONTHS}
_EN_ABBR["sept"] = 9

_UA_MONTH_RE = r"(?P<m>(?:" + "|".join(s for s, _ in _UA_MONTHS) + r")[а-яіїєґ]{0,4})"
_EN_MONTH_RE = (
    r"(?P<m>"
    + "|".join(sorted([n for n, _ in _EN_MONTHS] + list(_EN_ABBR), key=len, reverse=True))
    + r")\.?"
)

_UA_MARKER = r"(?:рр?\.|року|рік|році)"

_UA_DAY_MONTH_YEAR = re.compile(
    rf"(?<!\d)(?P<d>\d{{1,2}})\s+{_UA_MONTH_RE}\s+{_YEAR}", re.IGNORECASE
)
_UA_MONTH_YEAR = re.compile(rf"(?<![а-яіїєґ]){_UA_MONTH_RE}\s+{_YEAR}", re.IGNORECASE)
_UA_YEAR_MARKED = re.compile(
    rf"{_YEAR}(?:\s*[–—-]\s*\d{{2,4}})?\s*{_UA_MARKER}(?![а-яіїєґ])", re.IGNORECASE
)
_EN_DAY_MONTH_YEAR = re.compile(
    rf"(?<!\d)(?P<d>\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?{_EN_MONTH_RE},?\s+{_YEAR}",
    re.IGNORECASE,
)
_EN_MONTH_DAY_YEAR = re.compile(
    rf"(?<![a-z]){_EN_MONTH_RE}\s+(?:(?P<d>\d{{1,2}})(?:st|nd|rd|th)?,?\s+)?{_YEAR}",
    re.IGNORECASE,
)
_EN_IN_YEAR = re.compile(rf"(?<![a-z])in\s+{_YEAR}", re.IGNORECASE)


def _ua_month(token: str) -> int:
    low = token.lower()
    for stem, num in _UA_MONTHS:
        if low.startswith(stem):
            return num
    return 0


def _en_month(token: str) -> int:
    low = token.lower().rstrip(".")
    for name, num in _EN_MONTHS:
        if low == name:
            return num
    return _EN_ABBR.get(low, 0)


def extract_date(text: str) -> DateKey | None:
    """Перша (за позицією) явна дата в тексті або `None`.

    Рік — 1000–2099 з маркером («р.», «року», …), днем і місяцем, а в англійських
    текстах — поруч з місяцем чи після «in». Десятиліття, століття й голі числа
    не рахуються датою.
    """
    found: list[tuple[int, DateKey]] = []

    for m in _UA_DAY_MONTH_YEAR.finditer(text):
        month = _ua_month(m.group("m"))
        if month:
            found.append((m.start(), (int(m.group(3)), month, int(m.group("d")))))
    for m in _UA_MONTH_YEAR.finditer(text):
        month = _ua_month(m.group("m"))
        if month:
            found.append((m.start(), (int(m.group(2)), month, 0)))
    for m in _UA_YEAR_MARKED.finditer(text):
        found.append((m.start(), (int(m.group(1)), 0, 0)))
    for m in _EN_DAY_MONTH_YEAR.finditer(text):
        month = _en_month(m.group("m"))
        if month:
            found.append((m.start(), (int(m.group(3)), month, int(m.group("d")))))
    for m in _EN_MONTH_DAY_YEAR.finditer(text):
        month = _en_month(m.group("m"))
        if month:
            day = int(m.group("d")) if m.group("d") else 0
            found.append((m.start(), (int(m.group(3)), month, day)))
    for m in _EN_IN_YEAR.finditer(text):
        found.append((m.start(), (int(m.group(1)), 0, 0)))

    if not found:
        return None
    return min(found, key=lambda f: f[0])[1]


def _before(a: DateKey, b: DateKey) -> bool:
    """`a` строго раніша за `b` на спільній точності; неповні дати не порівнюються."""
    if a[0] != b[0]:
        return a[0] < b[0]
    if a[1] == 0 or b[1] == 0:
        return False
    if a[1] != b[1]:
        return a[1] < b[1]
    if a[2] == 0 or b[2] == 0:
        return False
    return a[2] < b[2]


def chronology_chain(
    units: list[UnitRec], members: set[uuid.UUID]
) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """Пари (раніша, пізніша) сусідніх за датою фактів серед `members`.

    Дати порівнюються лише на спільній точності: «1945» і «травень 1945» не
    впорядковуються. Ребро — між двома порівнянними ОЗ, між якими немає третього,
    порівнянного з обома; ОЗ з однаковою датою ребер між собою не мають.
    """
    dated: list[tuple[uuid.UUID, DateKey]] = []
    for u in units:
        if u.id in members and u.type == "fact":
            key = extract_date(u.text)
            if key is not None:
                dated.append((u.id, key))
    pairs: list[tuple[uuid.UUID, uuid.UUID]] = []
    for ai, ak in dated:
        for bi, bk in dated:
            if not _before(ak, bk):
                continue
            if any(_before(ak, ck) and _before(ck, bk) for _, ck in dated):
                continue
            pairs.append((ai, bi))
    return pairs
