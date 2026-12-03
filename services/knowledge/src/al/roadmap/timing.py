"""Оцінка часу проходження сфер і пакування етапів по тижнях."""

from __future__ import annotations

import math
from datetime import date, timedelta

from al.config import RoadmapParams
from al.graph import SphereInfo
from al.roadmap.model import Roadmap, Week


def sphere_minutes(info: SphereInfo, p: RoadmapParams) -> int:
    """Обчислює орієнтовний час вивчення сфери в хвилинах."""
    raw = (info.words / p.words_per_minute) * p.study_factor + (
        info.unit_count * p.minutes_per_unit
    )
    return math.ceil(raw)


def schedule(
    roadmap: Roadmap,
    hours_per_week: float,
    deadline: date | None = None,
    today: date | None = None,
) -> Roadmap:
    """Жадібно пакує етапи по тижнях без стиснення при перевищенні дедлайну."""
    weekly_cap = max(1, int(round(hours_per_week * 60)))
    weeks: list[Week] = []

    if roadmap.stages:
        cur_week_stages: list[int] = []
        cur_week_mins = 0
        rem_cap = weekly_cap

        for st in roadmap.stages:
            rem_stage = st.minutes
            if rem_stage == 0:
                if st.index not in cur_week_stages:
                    cur_week_stages.append(st.index)
                continue
            while rem_stage > 0:
                take = min(rem_stage, rem_cap)
                if st.index not in cur_week_stages:
                    cur_week_stages.append(st.index)
                cur_week_mins += take
                rem_stage -= take
                rem_cap -= take
                if rem_cap == 0:
                    weeks.append(
                        Week(
                            index=len(weeks),
                            stage_indices=cur_week_stages,
                            minutes=cur_week_mins,
                        )
                    )
                    cur_week_stages = []
                    cur_week_mins = 0
                    rem_cap = weekly_cap

        if cur_week_stages or cur_week_mins > 0:
            weeks.append(
                Week(
                    index=len(weeks),
                    stage_indices=cur_week_stages,
                    minutes=cur_week_mins,
                )
            )

    warnings = list(roadmap.warnings)
    fits_deadline: bool | None = None
    if deadline is not None:
        base_day = today or date.today()
        finish_day = base_day + timedelta(weeks=len(weeks))
        fits_deadline = finish_day <= deadline
        if not fits_deadline:
            warnings.append(
                f"Потрібно {len(weeks)} тиж. за поточного темпу, що перевищує дедлайн ({deadline.isoformat()})."
            )

    return roadmap.model_copy(
        update={
            "weeks": weeks,
            "fits_deadline": fits_deadline,
            "warnings": warnings,
        }
    )
