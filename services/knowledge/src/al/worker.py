"""Воркер обробки: бере запуски з черги `pipeline_runs` під оренду й веде конвеєр.

Claim — одна транзакція `FOR UPDATE SKIP LOCKED`; після коміту рядок не заблокований,
тож чекання слота конвеєра (`pipeline_slot`) не тримає жодних блокувань рядків.
Поки йде обробка, окремий потік продовжує оренду й серце воркера; оренда
продовжується й знімається лише доки `claimed_by` — цей воркер.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Mapping
from datetime import timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, Text, and_, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from al import pipeline as pipeline_mod
from al.db.models import PipelineRun, WorkerHeartbeat
from al.pipeline import StepFn
from al.progress import ProgressTracker, RunError

log = logging.getLogger(__name__)

# Серце вважається живим, доки молодше за 3 * idle_sleep + lease_seconds (типові значення).
DEFAULT_IDLE_SLEEP = 2.0
DEFAULT_LEASE_SECONDS = 90
# Як часто перевіряти batch-задачу запуску в `waiting`. Опитування дешеве (`batches.get`
# і повтор кроку з кешу), а кожна задача чекає в середньому пів інтервалу після
# готовності: 60 с давали ≈30 с зайвого очікування на кожну batch-фазу.
DEFAULT_POLL_SECONDS = 30


def heartbeat_alive_seconds(
    idle_sleep: float = DEFAULT_IDLE_SLEEP, lease_seconds: int = DEFAULT_LEASE_SECONDS
) -> float:
    return 3 * idle_sleep + lease_seconds


class Worker:
    def __init__(
        self,
        engine: Engine,
        *,
        worker_id: str,
        clients_factory: Callable[[UUID], Any],
        sink: Callable[[Any], None] | None = None,
        lease_seconds: int = DEFAULT_LEASE_SECONDS,
        renew_seconds: float = 30,
        poll_seconds: int = DEFAULT_POLL_SECONDS,
        idle_sleep: float = DEFAULT_IDLE_SLEEP,
        steps: Mapping[str, StepFn] | None = None,
        run_pipeline_fn: Callable[..., Any] = pipeline_mod.run_pipeline,
    ) -> None:
        self.engine = engine
        self.worker_id = worker_id
        self.clients_factory = clients_factory
        self.sink = sink
        self.lease_seconds = lease_seconds
        self.renew_seconds = renew_seconds
        self.poll_seconds = poll_seconds
        self.idle_sleep = idle_sleep
        self.steps = steps
        self.run_pipeline_fn = run_pipeline_fn

    # --- серце й оренда ---

    def _heartbeat(self, run_id: UUID | None) -> None:
        stmt = pg_insert(WorkerHeartbeat).values(
            worker_id=self.worker_id, beat_at=func.now(), current_run_id=run_id
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=[WorkerHeartbeat.worker_id],
            set_={"beat_at": func.now(), "current_run_id": run_id},
        )
        with self.engine.begin() as conn:
            conn.execute(stmt)

    def _lease_expr(self) -> Any:
        return func.now() + timedelta(seconds=self.lease_seconds)

    def _renew(self, run_id: UUID) -> bool:
        """Продовжує оренду, лише якщо запуск усе ще за цим воркером."""
        with self.engine.begin() as conn:
            res = conn.execute(
                update(PipelineRun)
                .where(PipelineRun.id == run_id, PipelineRun.claimed_by == self.worker_id)
                .values(lease_until=self._lease_expr())
            )
        return res.rowcount == 1

    def _release(self, run_id: UUID) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                update(PipelineRun)
                .where(PipelineRun.id == run_id, PipelineRun.claimed_by == self.worker_id)
                .values(claimed_by=None, lease_until=None)
            )

    # --- claim ---

    def claim_next(self) -> UUID | None:
        free = or_(PipelineRun.claimed_by.is_(None), PipelineRun.lease_until < func.now())
        waiting_due = and_(
            PipelineRun.status == "waiting",
            free,
            or_(
                PipelineRun.progress["at"].astext.is_(None),
                PipelineRun.progress["at"].astext.cast(PipelineRun.lease_until.type)
                < func.now() - timedelta(seconds=self.poll_seconds),
            ),
        )
        # Воркер бере лише запуски, створені через API: intake пише непорожній `profile`
        # (разом зі зняттям своєї оренди), а запуски CLI (`al build`, експерименти)
        # лишають типове `{}` — їх воркер не чіпає, щоб не палити платні виклики LLM.
        from_api = PipelineRun.profile.cast(Text) != "{}"
        candidates = and_(
            from_api,
            or_(
                and_(PipelineRun.status == "pending", free),
                and_(
                    PipelineRun.status == "running",
                    or_(
                        PipelineRun.claimed_by.is_(None),
                        PipelineRun.lease_until.is_(None),
                        PipelineRun.lease_until < func.now(),
                    ),
                ),
                waiting_due,
            ),
        )
        with Session(self.engine) as s:
            run_id = s.execute(
                select(PipelineRun.id)
                .where(candidates)
                .order_by(PipelineRun.created_at)
                .limit(1)
                .with_for_update(skip_locked=True)
            ).scalar_one_or_none()
            if run_id is None:
                return None
            s.execute(
                update(PipelineRun)
                .where(PipelineRun.id == run_id)
                .values(claimed_by=self.worker_id, lease_until=self._lease_expr())
            )
            s.commit()
            return run_id

    # --- обробка ---

    def process(self, run_id: UUID) -> str:
        with self.engine.connect() as conn:
            current = conn.execute(
                select(PipelineRun.status).where(PipelineRun.id == run_id)
            ).scalar_one_or_none()
        if current in ("done", "failed"):
            self._release(run_id)
            return str(current)
        tracker = ProgressTracker(self.engine, run_id, sink=self.sink)
        done_before = tracker.snapshot().steps_done
        stop = threading.Event()
        lost = threading.Event()
        keeper = threading.Thread(
            target=self._keep_alive,
            args=(run_id, stop, lost),
            name=f"lease-{run_id}",
            daemon=True,
        )
        keeper.start()
        status = "lost"
        try:
            try:
                result = self.run_pipeline_fn(
                    self.engine,
                    run_id,
                    self.clients_factory,
                    steps=self.steps,
                    wait_batch=False,
                    tracker=tracker,
                )
                status = str(result.status)
                if lost.is_set():
                    pass
                elif status == "pending" and tracker.snapshot().steps_done == done_before:
                    status = self._fail(
                        tracker,
                        run_id,
                        RunError(
                            code="stalled",
                            message="Обробка зупинилася без прогресу.",
                            retryable=True,
                        ),
                    )
            except Exception as exc:
                log.error("Помилка обробки запуску %s: %s", run_id, type(exc).__name__)
                if not lost.is_set():
                    # Помилку кроку (`step_failed`) трекер уже тримає: не затираємо її
                    # загальною `worker_error`, інакше губляться крок і `retryable`.
                    snap = tracker.snapshot()
                    from_step = snap.status == "failed" and snap.error is not None
                    status = self._fail(
                        tracker,
                        run_id,
                        None
                        if from_step
                        else RunError(
                            code="worker_error",
                            message="Внутрішня помилка обробки.",
                            retryable=True,
                        ),
                    )
        finally:
            stop.set()
            keeper.join(timeout=5)
            if lost.is_set():
                log.warning("Оренду запуску %s втрачено; статус не пишу.", run_id)
                status = "lost"
            else:
                self._release(run_id)
        return status

    def _fail(self, tracker: ProgressTracker, run_id: UUID, error: RunError | None) -> str:
        """Ставить `failed` і знімає оренду однією транзакцією, лише поки запуск за цим воркером."""
        with self.engine.begin() as conn:
            res = conn.execute(
                update(PipelineRun)
                .where(PipelineRun.id == run_id, PipelineRun.claimed_by == self.worker_id)
                .values(status="failed", claimed_by=None, lease_until=None)
            )
        if res.rowcount != 1:
            log.warning("Запуск %s більше не за цим воркером; failed не пишу.", run_id)
            return "lost"
        tracker.run_status("failed", error)
        return "failed"

    def _keep_alive(self, run_id: UUID, stop: threading.Event, lost: threading.Event) -> None:
        while not stop.wait(self.renew_seconds):
            try:
                if not self._renew(run_id):
                    lost.set()
                    return
                self._heartbeat(run_id)
            except Exception as exc:
                log.warning("Не вдалося продовжити оренду %s: %s", run_id, type(exc).__name__)

    # --- цикл ---

    def run_once(self) -> bool:
        self._heartbeat(None)
        run_id = self.claim_next()
        if run_id is None:
            return False
        self._heartbeat(run_id)
        try:
            self.process(run_id)
        finally:
            self._heartbeat(None)
        return True

    def run_forever(self, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                worked = self.run_once()
            except Exception as exc:
                log.error("Збій ітерації воркера: %s", type(exc).__name__)
                worked = False
            if not worked:
                stop.wait(self.idle_sleep)
