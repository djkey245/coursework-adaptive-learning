"""Тести зіставлення сфер за назвою й ембедингом."""

from __future__ import annotations

import math
from uuid import uuid4

import networkx as nx

from al.gold.match import match_spheres
from al.graph import GraphView, SphereInfo


def _gv(items: list[tuple[str, str]]) -> tuple[GraphView, list]:
    ids = [uuid4() for _ in items]
    spheres = {
        sid: SphereInfo(
            id=sid,
            name=name,
            description=desc,
            book_order=i,
            doc_node_id=None,
            unit_count=0,
            words=0,
        )
        for i, (sid, (name, desc)) in enumerate(zip(ids, items, strict=True))
    }
    g = nx.DiGraph()
    for sid in ids:
        g.add_node(sid)
    return GraphView(spheres=spheres, prereq=g), ids


def test_match_spheres_normalized_name_and_ambiguous_embedding() -> None:
    pred, (p1, p2) = _gv([("  хМеЛьНиЧчИнА ", "Опис"), ("Невідома сфера", "Опис")])
    gold, (g1, g2, g3) = _gv(
        [("Хмельниччина", "Опис"), ("Кандидат А", "Схожий"), ("Кандидат Б", "Схожий")]
    )

    def _norm(v: list[float]) -> list[float]:
        n = math.sqrt(sum(x * x for x in v))
        return [x / n for x in v]

    class _AmbEmb:
        def embed(self, texts, *, task, model, meta, dim=1536):
            out = []
            for t in texts:
                if "Невідома" in t:
                    out.append(_norm([1.0, 0.0] + [0.0] * (dim - 2)))
                elif "Кандидат А" in t:
                    out.append(_norm([0.95, 0.05] + [0.0] * (dim - 2)))
                else:
                    out.append(_norm([0.94, 0.06] + [0.0] * (dim - 2)))
            return out

    m = match_spheres(pred, gold, _AmbEmb())  # type: ignore[arg-type]
    assert m.pairs == {p1: g1}
    assert len(m.ambiguous) == 1
    assert m.ambiguous[0][0] == p2
    assert set(m.ambiguous[0][1]) == {g2, g3}
