"""Тести застосування правок, diff та виявлення циклів."""

from __future__ import annotations

from uuid import uuid4

import networkx as nx
import pytest

from al.config import RoadmapParams
from al.edits.apply import apply_ops, preview
from al.edits.ops import (
    AddPrerequisite,
    EditRejected,
    MarkKnown,
    SetTimeBudget,
    UnmarkKnown,
)
from al.graph import GraphView, SphereInfo
from al.roadmap.model import Overrides


def _demo_gv():
    a, b, d = uuid4(), uuid4(), uuid4()
    spheres = {
        a: SphereInfo(
            id=a, name="A", description="", book_order=0, doc_node_id=None, unit_count=2, words=360
        ),
        b: SphereInfo(
            id=b, name="B", description="", book_order=1, doc_node_id=None, unit_count=2, words=360
        ),
        d: SphereInfo(
            id=d, name="D", description="", book_order=2, doc_node_id=None, unit_count=2, words=360
        ),
    }
    g = nx.DiGraph([(a, b), (b, d)])
    return GraphView(spheres=spheres, prereq=g), (a, b, d)


def test_mark_known_and_unmark_known_diff() -> None:
    gv, (_a, b, d) = _demo_gv()
    ov = Overrides()
    rm_after, d1, _ = preview(gv, [d], ov, [MarkKnown(sphere_id=b)], RoadmapParams())
    assert d1.removed == [b]
    assert d1.minutes_delta < 0
    # Тема лишається на своєму місці в етапі, лише з позначкою «знаю».
    assert any(b in st.sphere_ids and b in st.marks.known for st in rm_after.stages)

    ov_marked = apply_ops(ov, [MarkKnown(sphere_id=b)])
    rm_restored, d2, _ = preview(gv, [d], ov_marked, [UnmarkKnown(sphere_id=b)], RoadmapParams())
    assert d2.added == [b]
    assert any(b in st.todo_ids() for st in rm_restored.stages)


def test_add_prerequisite_cycle_rejected_with_names() -> None:
    gv, (_a, b, d) = _demo_gv()
    with pytest.raises(EditRejected) as exc_info:
        preview(
            gv,
            [d],
            Overrides(),
            [AddPrerequisite(src_id=d, dst_id=b)],
            RoadmapParams(),
        )
    assert "D" in exc_info.value.reason and "B" in exc_info.value.reason


def test_set_time_budget_changes_weeks_not_stages() -> None:
    gv, (_a, _b, d) = _demo_gv()
    rm1, _, _ = preview(gv, [d], Overrides(), [], RoadmapParams(), hours_per_week=10.0)
    rm2, _, targets_used = preview(
        gv,
        [d],
        Overrides(),
        [SetTimeBudget(hours_per_week=1.0)],
        RoadmapParams(),
        hours_per_week=10.0,
    )
    assert [st.sphere_ids for st in rm1.stages] == [st.sphere_ids for st in rm2.stages]
    assert len(rm2.weeks) >= len(rm1.weeks)
    assert targets_used == [d]
