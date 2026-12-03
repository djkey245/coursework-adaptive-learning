"""Самокалібрування прогнозу часу (ADR-0019): спостереження завершених запусків у БД.

Після завершення запуск записує в `pipeline_runs.eta_inputs.observed`, у скільки
разів кожен його крок був довшим за статичний план, і тривалість batch-задачі.
Нові запуски беруть медіани останніх спостережень (`load_calibration`).
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from al.config import RunConfig
from al.db.models import LlmCall, Page, PipelineRun
from al.eta import Calibration, calibrate, observe, plan_run

log = logging.getLogger(__name__)

# Скільки останніх завершених запусків переглядати й скільки спостережень кроку брати.
SCAN_RUNS = 30
WINDOW = 5


def _parse_ts(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(value) if value else None
    except (TypeError, ValueError):
        return None


def step_durations(steps: dict[str, Any]) -> dict[str, float]:
    """Фактична тривалість завершених кроків за `pipeline_runs.steps`."""
    out: dict[str, float] = {}
    for name, st in (steps or {}).items():
        if (st or {}).get("status") != "done":
            continue
        begin, end = _parse_ts(st.get("started_at")), _parse_ts(st.get("finished_at"))
        if begin and end:
            out[name] = max(0.0, (end - begin).total_seconds())
    return out


def run_chars(session: Session, run: PipelineRun) -> int:
    """Символи книги запуску: з прийому файлу або з прочитаних сторінок."""
    chars = (run.eta_inputs or {}).get("chars")
    if isinstance(chars, int) and chars > 0:
        return chars
    total = session.execute(
        select(func.coalesce(func.sum(func.length(Page.text)), 0)).where(Page.run_id == run.id)
    ).scalar_one()
    return int(total)


def _cached_share(session: Session, run_id: UUID) -> dict[str, float]:
    rows = session.execute(
        select(
            LlmCall.step,
            func.count().filter(LlmCall.cached.is_(True)),
            func.count(),
        )
        .where(LlmCall.run_id == run_id)
        .group_by(LlmCall.step)
    ).all()
    return {step: hit / total for step, hit, total in rows if total}


def record_observation(engine: Engine, run_id: UUID) -> None:
    """Записує спостереження завершеного запуску; помилки лише логуються."""
    try:
        with Session(engine) as s:
            run = s.get(PipelineRun, run_id)
            if run is None or run.status != "done":
                return
            cfg = RunConfig.model_validate(run.config)
            plan = plan_run(cfg, run_chars(s, run))
            observed = observe(plan, step_durations(run.steps), _cached_share(s, run_id))
            run.eta_inputs = {**(run.eta_inputs or {}), "observed": observed}
            s.commit()
    except Exception:
        log.exception("Не вдалося записати спостереження часу запуску %s", run_id)


def load_calibration(session: Session, *, exclude: UUID | None = None) -> Calibration:
    """Калібрування з останніх завершених запусків (від найновіших)."""
    stmt = (
        select(PipelineRun.eta_inputs["observed"])
        .where(PipelineRun.status == "done", PipelineRun.eta_inputs.has_key("observed"))
        .order_by(PipelineRun.created_at.desc())
        .limit(SCAN_RUNS)
    )
    if exclude is not None:
        stmt = stmt.where(PipelineRun.id != exclude)
    observations = [o for o in session.execute(stmt).scalars() if isinstance(o, dict)]
    return calibrate(observations, window=WINDOW)
