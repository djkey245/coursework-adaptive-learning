"""Тести формули часу сфери та розкладу по тижнях."""

from __future__ import annotations

from datetime import date, timedelta
from uuid import uuid4

from al.config import RoadmapParams
from al.graph import SphereInfo
from al.roadmap.model import Roadmap, Stage
from al.roadmap.timing import schedule, sphere_minutes


def test_sphere_minutes_formula() -> None:
    info = SphereInfo(
        id=uuid4(),
        name="S",
        description="",
        book_order=0,
        doc_node_id=None,
        unit_count=5,
        words=1800,
    )
    assert sphere_minutes(info, RoadmapParams()) == 25


def test_schedule_weekly_packing_and_deadline_warning() -> None:
    rm = Roadmap(
        run_id=uuid4(),
        goal="Ціль",
        targets=[],
        stages=[
            Stage(index=0, sphere_ids=[], minutes=120),
            Stage(index=1, sphere_ids=[], minutes=60),
            Stage(index=2, sphere_ids=[], minutes=200),
        ],
        total_minutes=380,
    )
    today = date(2026, 12, 1)
    deadline = today + timedelta(weeks=2)
    scheduled = schedule(rm, hours_per_week=2.0, deadline=deadline, today=today)

    assert [w.stage_indices for w in scheduled.weeks] == [[0], [1, 2], [2], [2]]
    assert scheduled.fits_deadline is False
    assert any("4" in w for w in scheduled.warnings)
