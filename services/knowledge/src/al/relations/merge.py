"""Злиття сутностей ОЗ: кандидати пар, суворе правило для осіб, контекст питання.

Особи не йдуть на decision: «особа — особа» зливаються лише детерміновано
(`person_merges`), «особа — не-особа» — ніколи (ADR-0010).
"""

from __future__ import annotations

import uuid

import numpy as np

from al.prompts.registry import render
from al.relations.entities import Entity, norm_text
from al.relations.units import UnitRec

MERGE_PROMPT = "entity_merge@v1"


def _pair(a: int, b: int) -> tuple[int, int]:
    return (min(a, b), max(a, b))


def same_name_pairs(ents: list[Entity]) -> set[tuple[int, int]]:
    """Пари сутностей з однаковою нормалізованою назвою й різним kind (завжди кандидати)."""
    by_name: dict[str, list[Entity]] = {}
    for e in ents:
        by_name.setdefault(norm_text(e.name), []).append(e)
    pairs: set[tuple[int, int]] = set()
    for group in by_name.values():
        for i, a in enumerate(group):
            for b in group[i + 1 :]:
                if a.kind != b.kind and a.id != b.id:
                    pairs.add(_pair(a.id, b.id))
    return pairs


def cosine_pairs(
    ents: list[Entity], vecs: list[list[float]], min_cos: float, top: int
) -> list[tuple[int, int]]:
    """До `top` найближчих (cos ≥ min_cos) сусідів будь-якого kind; пари унікальні, без self."""
    if not ents:
        return []
    m = np.array(vecs, dtype=float)
    m /= np.linalg.norm(m, axis=1, keepdims=True).clip(min=1e-12)
    sim = m @ m.T
    pairs: set[tuple[int, int]] = set()
    for r in range(len(ents)):
        n = 0
        # Стабільне сортування: за рівних косинусів — менший індекс.
        for c in np.argsort(-sim[r], kind="stable"):
            if c == r:
                continue
            if sim[r, c] < min_cos or n >= top:
                break
            a, b = ents[r].id, ents[int(c)].id
            if a != b:
                pairs.add(_pair(a, b))
            n += 1
    return sorted(pairs)


def person_merges(ents: list[Entity]) -> list[tuple[int, int]]:
    """Детерміновані злиття осіб за короткою формою імені.

    Токени — `norm_text(name).split()`. Пара (коротка, довга) зливається, якщо
    токени короткої — непорожня власна підмножина токенів довшої (або множини
    рівні за різних назв), і рівно одна інша особа книги має надмножину токенів
    короткої форми. Неоднозначна коротка форма («Хмельницький» при Богдані та
    Юрії) не зливається ні з ким.
    """
    persons = [(e, frozenset(norm_text(e.name).split())) for e in ents if e.kind == "person"]
    pairs: set[tuple[int, int]] = set()
    for short, s_tok in persons:
        if not s_tok:
            continue
        supers = [
            (other, o_tok) for other, o_tok in persons if other.id != short.id and s_tok <= o_tok
        ]
        if len(supers) != 1:
            continue
        long, l_tok = supers[0]
        if s_tok < l_tok or short.name != long.name:
            pairs.add(_pair(short.id, long.id))
    return sorted(pairs)


def merge_candidates(
    ents: list[Entity], vecs: list[list[float]], *, min_cos: float, top: int
) -> list[tuple[int, int]]:
    """`same_name_pairs ∪ cosine_pairs` без пар, де хоча б одна сутність — особа."""
    kind_of = {e.id: e.kind for e in ents}
    pairs = same_name_pairs(ents) | set(cosine_pairs(ents, vecs, min_cos, top))
    return sorted(p for p in pairs if kind_of[p[0]] != "person" and kind_of[p[1]] != "person")


def merge_question(a: Entity, b: Entity) -> str:
    return f"Чи «{a.name}» ({a.kind}) і «{b.name}» ({b.kind}) — та сама сутність?"


def merge_context(
    a: Entity, b: Entity, units_by_id: dict[uuid.UUID, UnitRec], context_units: int
) -> str:
    """Шапка `entity_merge@v1` + до `context_units` перших у книзі ОЗ (лише текст) кожної сутності."""
    header = render(MERGE_PROMPT).rstrip("\n")
    lines = [header, f"Порівнюються сутності «{a.name}» і «{b.name}».", ""]

    def dist(e: Entity) -> str:
        return ", ".join(f"{k} {n}" for k, n in sorted(e.kinds.items(), key=lambda kv: -kv[1]))

    for ent in (a, b):
        lines.append(f"Згадки «{ent.name}» ({dist(ent)}):")
        ids = sorted(ent.unit_ids, key=lambda i: (units_by_id[i].order, i))[:context_units]
        lines += [f"- {units_by_id[i].text}" for i in ids]
        lines.append("")
    return "\n".join(lines).rstrip()
