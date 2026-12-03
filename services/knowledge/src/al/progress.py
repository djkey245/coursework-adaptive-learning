"""Прогрес обробки: подія `RunProgress` і `ProgressTracker`.

Трекер зберігає знімок прогресу у `pipeline_runs.progress` власними короткими
транзакціями й оновлює лише `progress` та `progress_seq`: сесії конвеєра пишуть
`status`/`steps` того самого рядка, тож жодна з сторін не затирає іншу й не
блокується нею. Викликати трекер можна з потоків гілок і пулу `pmap`.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from datetime import UTC, datetime
from typing import Any, Literal, cast
from uuid import UUID

from pydantic import BaseModel, SerializerFunctionWrapHandler, field_serializer
from sqlalchemy import Engine, Text, func, or_, select, update
from sqlalchemy.orm import Session

from al.config import RunConfig, required_steps
from al.db.models import (
    AssocEdge,
    Chunk,
    PipelineRun,
    Skill,
    Sphere,
    SphereEdge,
    Unit,
)
from al.eta import (
    Calibration,
    StepPlan,
    StepState,
    plan_run,
    remaining_seconds,
    smooth,
    stages_for,
)
from al.eta_history import load_calibration, run_chars, step_durations

log = logging.getLogger(__name__)

Stage = Literal["structure", "knowledge", "evidence", "links"]

STAGE_OF_STEP: dict[str, Stage] = {
    "ingest": "structure",
    "tree": "structure",
    "chunk_index": "structure",
    "chunk_embed": "structure",
    "extract": "knowledge",
    "normalize": "knowledge",
    "ground": "evidence",
    "entities": "evidence",
    "bind": "links",
    "edges": "links",
    "validate": "links",
    "associate": "links",
    "skills": "links",
}
_STAGE_ORDER: tuple[Stage, ...] = ("structure", "knowledge", "evidence", "links")


class ActiveStep(BaseModel):
    step: str
    done: int | None = None
    total: int | None = None


class BatchInfo(BaseModel):
    state: str
    since: datetime


class RunError(BaseModel):
    step: str | None = None
    code: str
    message: str
    retryable: bool


class RunCounts(BaseModel):
    """Скільки сутностей уже побудовано; ключ з'являється після відповідного кроку."""

    chunks: int | None = None
    spheres: int | None = None
    units: int | None = None
    prerequisites: int | None = None
    associations: int | None = None
    skills: int | None = None


class RunEta(BaseModel):
    """Орієнтовний час: `seconds_left` до кінця, `starts_in` — до старту (лише в черзі)."""

    seconds_left: int | None = None
    # `batch` — запуск чекає на Batch API; `seconds_left` тоді — оцінка з урахуванням
    # типової тривалості batch-задачі (ADR-0019). `batch_unknown` лишився для старих подій.
    basis: Literal["estimate", "observed", "batch", "batch_unknown"] = "estimate"
    starts_in: int | None = None


class RunProgress(BaseModel):
    run_id: UUID
    seq: int
    at: datetime
    status: str
    queue_position: int | None = None
    stage: str | None = None
    steps_done: int = 0
    step_count: int = 0
    active: list[ActiveStep] = []
    batch: BatchInfo | None = None
    error: RunError | None = None
    counts: RunCounts | None = None
    eta: RunEta | None = None

    @field_serializer("counts", mode="wrap")
    def _counts_without_none(
        self, value: RunCounts | None, handler: SerializerFunctionWrapHandler
    ) -> Any:
        # Схема лишається `RunCounts` (шість необов'язкових int), а в подію не потрапляють None.
        dumped = handler(value)
        if isinstance(dumped, dict):
            return {k: v for k, v in dumped.items() if v is not None}
        return dumped


def _runs_ahead(run: PipelineRun) -> tuple[Any, ...]:
    """Умови відбору `pending` запусків, які воркер візьме раніше за `run`."""
    # Рахуємо лише те, що воркер справді візьме: запуски API (непорожній `profile`)
    # без живої оренди; CLI-запуски й застряглі intake позицію не збільшують.
    return (
        PipelineRun.status == "pending",
        PipelineRun.created_at < run.created_at,
        PipelineRun.profile.cast(Text) != "{}",
        or_(
            PipelineRun.claimed_by.is_(None),
            PipelineRun.lease_until.is_(None),
            PipelineRun.lease_until < func.now(),
        ),
    )


def queue_position(session: Session, run_id: UUID) -> int | None:
    """Місце в черзі: 1 + кількість `pending` запусків, створених раніше; не `pending` — None."""
    run = session.get(PipelineRun, run_id)
    if run is None or run.status != "pending":
        return None
    ahead = session.execute(
        select(func.count()).select_from(PipelineRun).where(*_runs_ahead(run))
    ).scalar_one()
    return int(ahead) + 1


def queue_wait_seconds(session: Session, run: PipelineRun) -> int:
    """Сума `expected_seconds` запусків попереду в черзі; NULL рахується як 0."""
    total = session.execute(
        select(func.coalesce(func.sum(PipelineRun.expected_seconds), 0.0)).where(*_runs_ahead(run))
    ).scalar_one()
    return round(float(total))


def run_eta(session: Session, run: PipelineRun) -> RunEta:
    """Орієнтовний час до кінця запуску за його збереженим станом (той самий розрахунок, що й у прогресі)."""
    tracker = ProgressTracker(cast(Engine, session.get_bind()), run.id)
    tracker._status = run.status
    return tracker._eta(session, run, tracker._step_names_of(run), commit=False)


def _parse_ts(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(value) if value else None
    except (TypeError, ValueError):
        return None


class ProgressTracker:
    """Збирає події прогресу запуску, зберігає знімок у БД і віддає його в `sink`."""

    def __init__(
        self,
        engine: Engine,
        run_id: UUID,
        *,
        sink: Callable[[RunProgress], None] | None = None,
        min_interval: float = 2.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._engine = engine
        self._run_id = run_id
        self._sink = sink
        self._min_interval = min_interval
        self._clock = clock
        self._lock = threading.Lock()
        self._status = "pending"
        self._active: dict[str, ActiveStep] = {}
        self._last_finished: str | None = None
        self._batch: BatchInfo | None = None
        self._error: RunError | None = None
        self._seq = 0
        self._last_progress_at: float | None = None
        self._step_names: list[str] | None = None
        self._counts = RunCounts()
        self._counts_loaded = False
        self._started: dict[str, float] = {}
        self._actual: dict[str, float] = {}
        self._cfg: RunConfig | None = None
        self._calibration: Calibration | None = None
        self._chars = 0
        self._prev_eta: tuple[float, datetime] | None = None
        self._prev_loaded = False

    def set_steps(self, names: Sequence[str]) -> None:
        """Задає обов'язкові кроки запуску (типово — з конфігу запуску)."""
        with self._lock:
            self._step_names = list(names)

    # --- події ---

    def run_status(self, status: str, error: RunError | None = None) -> None:
        with self._lock:
            self._status = status
            if error is not None:
                self._error = error
            elif status in ("running", "done"):
                self._error = None
            if status == "done":
                self._active.clear()
                self._batch = None
            self._emit()

    def step_started(self, step: str) -> None:
        with self._lock:
            self._active[step] = ActiveStep(step=step)
            self._started[step] = self._clock()
            self._status = "running"
            self._batch = None
            self._emit()

    def step_progress(self, step: str, done: int, total: int) -> None:
        with self._lock:
            self._active[step] = ActiveStep(step=step, done=done, total=total)
            now = self._clock()
            last = self._last_progress_at
            if last is not None and now - last < self._min_interval:
                return
            self._last_progress_at = now
            self._emit()

    def step_finished(self, step: str) -> None:
        with self._lock:
            self._active.pop(step, None)
            self._last_finished = step
            started = self._started.pop(step, None)
            if started is not None:
                self._actual[step] = self._clock() - started
            self._refresh_counts([step])
            self._emit()

    def step_waiting(self, step: str, state: str) -> None:
        with self._lock:
            self._active.setdefault(step, ActiveStep(step=step))
            self._status = "waiting"
            if self._batch is None or self._batch.state != state:
                self._batch = BatchInfo(state=state, since=datetime.now(UTC))
            self._emit()

    def step_failed(self, step: str, message: str) -> None:
        with self._lock:
            self._active.pop(step, None)
            self._status = "failed"
            self._error = RunError(
                step=step,
                code="step_failed",
                message=message,
                # Повтор читання документа нічого не змінить (спека §4.4).
                retryable=step != "ingest",
            )
            self._emit()

    def snapshot(self) -> RunProgress:
        with self._lock:
            return self._build(self._seq)

    # --- внутрішнє ---

    def _stage(self) -> str | None:
        stages = [STAGE_OF_STEP[s] for s in self._active if s in STAGE_OF_STEP]
        if stages:
            return min(stages, key=_STAGE_ORDER.index)
        if self._last_finished is not None:
            return STAGE_OF_STEP.get(self._last_finished)
        return None

    def _step_names_of(self, run: PipelineRun) -> list[str]:
        if self._step_names is not None:
            return self._step_names
        return required_steps(RunConfig.model_validate(run.config))

    def _refresh_counts(self, steps: Iterable[str]) -> None:
        """Перераховує лічильники сутностей після кроків `steps` (COUNT(*) за `run_id`)."""
        wanted = set(steps)
        rid = self._run_id

        def count(model: Any, *where: Any) -> int:
            return int(
                s.execute(
                    select(func.count()).select_from(model).where(model.run_id == rid, *where)
                ).scalar_one()
            )

        try:
            with Session(self._engine) as s:
                if "chunk_index" in wanted:
                    self._counts.chunks = count(Chunk)
                if wanted & {"normalize", "ground"}:
                    self._counts.spheres = count(Sphere)
                    self._counts.units = count(Unit)
                if "validate" in wanted:
                    self._counts.prerequisites = count(
                        SphereEdge,
                        SphereEdge.type == "prerequisite",
                        SphereEdge.status == "approved",
                    )
                if "associate" in wanted:
                    self._counts.associations = count(AssocEdge)
                if "skills" in wanted:
                    self._counts.skills = count(Skill)
        except Exception:
            log.exception("Не вдалося порахувати сутності запуску %s", self._run_id)

    def _plan(self, session: Session, run: PipelineRun) -> tuple[RunConfig, dict[str, StepPlan]]:
        """План кроків запуску з калібруванням; символи й калібрування кешуються."""
        if self._cfg is None:
            self._cfg = RunConfig.model_validate(run.config)
        if self._calibration is None:
            self._calibration = load_calibration(session, exclude=run.id)
        if not self._chars:
            self._chars = run_chars(session, run)
        parse = (run.eta_inputs or {}).get("parse_seconds")
        plan = plan_run(
            self._cfg,
            self._chars,
            parse_seconds=float(parse) if isinstance(parse, int | float) else None,
            calibration=self._calibration,
        )
        return self._cfg, plan

    def _states(self, run: PipelineRun, names: list[str]) -> dict[str, StepState]:
        steps: dict[str, Any] = run.steps or {}
        durations = step_durations(steps)
        now = datetime.now(UTC)
        states: dict[str, StepState] = {}
        for n in names:
            st = steps.get(n) or {}
            if n in self._actual:
                states[n] = StepState("done", self._actual[n])
            elif n in durations:
                states[n] = StepState("done", durations[n])
            elif n in self._active or st.get("status") == "waiting_batch":
                # Старт кроку з БД переживає повтори batch-кроку воркером; інакше — годинник трекера.
                began = _parse_ts(st.get("started_at"))
                if began is not None:
                    elapsed = (now - began).total_seconds()
                else:
                    elapsed = self._clock() - self._started.get(n, self._clock())
                active = self._active.get(n)
                fraction = None
                if active is not None and active.total and active.done is not None:
                    fraction = min(1.0, active.done / active.total)
                status = "waiting" if st.get("status") == "waiting_batch" else "running"
                states[n] = StepState(status, max(0.0, elapsed), fraction)
        return states

    def _eta(self, session: Session, run: PipelineRun, names: list[str], *, commit: bool) -> RunEta:
        if self._status == "done":
            return RunEta(seconds_left=0, basis="observed")
        if self._status == "failed":
            return RunEta(seconds_left=None, basis="estimate")
        cfg, plan = self._plan(session, run)
        stages = stages_for(names, parallel=cfg.concurrency > 1)
        if self._status == "pending":
            left = run.expected_seconds
            if left is None:
                left = remaining_seconds(plan, {}, stages, cfg.eta).seconds
            return RunEta(
                seconds_left=round(left),
                basis="estimate",
                starts_in=queue_wait_seconds(session, run),
            )
        rem = remaining_seconds(plan, self._states(run, names), stages, cfg.eta)
        now = datetime.now(UTC)
        if self._prev_eta is None and not self._prev_loaded:
            self._prev_loaded = True
            prev = (run.progress or {}).get("eta") or {}
            at = _parse_ts((run.progress or {}).get("at"))
            if isinstance(prev.get("seconds_left"), int | float) and at is not None:
                self._prev_eta = (float(prev["seconds_left"]), at)
        shown = rem.seconds
        if self._prev_eta is not None:
            value, at = self._prev_eta
            shown = smooth(rem.seconds, value, (now - at).total_seconds(), cfg.eta)
        if commit:
            self._prev_eta = (shown, now)
        basis: Literal["estimate", "observed", "batch"] = (
            "batch" if self._status == "waiting" else "observed" if rem.observed else "estimate"
        )
        return RunEta(seconds_left=round(shown), basis=basis)

    def _build(self, seq: int, *, commit: bool = False) -> RunProgress:
        with Session(self._engine) as s:
            run = s.get(PipelineRun, self._run_id)
            if run is None:
                done, count, pos, eta = 0, len(self._step_names or []), None, None
            else:
                names = self._step_names_of(run)
                steps: dict[str, Any] = run.steps or {}
                done_steps = [n for n in names if (steps.get(n) or {}).get("status") == "done"]
                done, count = len(done_steps), len(names)
                if not self._counts_loaded:
                    # Новий трекер (повтор, перезапуск воркера): підхоплюємо вже готові кроки.
                    self._counts_loaded = True
                    self._refresh_counts(done_steps)
                pos = queue_position(s, self._run_id) if self._status == "pending" else None
                eta = self._eta(s, run, names, commit=commit)
        counts = self._counts.model_copy()
        return RunProgress(
            run_id=self._run_id,
            seq=seq,
            at=datetime.now(UTC),
            status=self._status,
            queue_position=pos,
            stage=self._stage(),
            steps_done=done,
            step_count=count,
            active=list(self._active.values()),
            batch=self._batch,
            error=self._error,
            counts=counts if counts.model_dump() else None,
            eta=eta,
        )

    def _emit(self) -> None:
        """Зберігає знімок і кличе sink; викликається під замком."""
        try:
            event = self._persist()
        except Exception:
            log.exception("Не вдалося зберегти прогрес запуску %s", self._run_id)
            return
        if self._sink is not None:
            try:
                self._sink(event)
            except Exception:
                log.exception("Помилка sink прогресу запуску %s", self._run_id)

    def _persist(self) -> RunProgress:
        with self._engine.begin() as conn:
            new_seq = conn.execute(
                update(PipelineRun)
                .where(PipelineRun.id == self._run_id)
                .values(progress_seq=PipelineRun.progress_seq + 1)
                .returning(PipelineRun.progress_seq)
            ).scalar_one_or_none()
            self._seq = new_seq if new_seq is not None else self._seq + 1
            event = self._build(self._seq, commit=True)
            conn.execute(
                update(PipelineRun)
                .where(PipelineRun.id == self._run_id)
                .values(progress=event.model_dump(mode="json"))
            )
        return event
