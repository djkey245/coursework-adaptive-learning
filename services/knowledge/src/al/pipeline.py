"""Детермінований контролер конвеєра з контрольними точками в БД."""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from al.config import OPTIONAL_STEPS, PIPELINE_STEPS, RunConfig, config_hash
from al.db.models import Book, PipelineRun, ValidationEvent
from al.db.session import make_session_factory, session_scope
from al.eta import PIPELINE_STAGES
from al.eta_history import record_observation
from al.llm.base import BatchPendingError, Clients, RawClients
from al.llm.fakes import make_fake_raw_clients
from al.llm.fallback import SelfReportedDecision
from al.llm.gemini import GeminiRaw
from al.llm.journal import journaled
from al.progress import ProgressTracker
from al.queue import pipeline_slot
from al.ratelimit import PgTokenLimiter
from al.steps.associate import run_associate
from al.steps.bind import run_bind
from al.steps.chunk_embed import run_chunk_embed
from al.steps.chunk_index import run_chunk_index
from al.steps.edges import run_edges
from al.steps.entities import run_entities
from al.steps.extract import run_extract
from al.steps.ground import run_ground
from al.steps.ingest import run_ingest
from al.steps.normalize import run_normalize
from al.steps.skills import run_skills
from al.steps.tree import run_tree
from al.steps.validate import run_validate


class StepOrderError(Exception):
    """Спроба виконати крок, коли попередні кроки ще не завершено."""


@dataclass
class StepContext:
    session: Session
    run: PipelineRun
    book: Book
    config: RunConfig
    clients: Clients
    source_path: Path
    current_step: str = ""
    wait_batch: bool = True
    pending_batch_job: str | None = None
    pending_batch_phase: str | None = None
    tracker: ProgressTracker | None = None

    def progress(self, done: int, total: int) -> None:
        """Повідомляє про прогрес усередині кроку; без трекера — нічого не робить."""
        if self.tracker is not None:
            self.tracker.step_progress(self.current_step, done, total)

    def progress_counter(self, total: int) -> Callable[[], None]:
        """Потокобезпечний лічильник для `pmap(on_done=...)`."""
        if self.tracker is None:
            return lambda: None
        lock = threading.Lock()
        count = 0

        def tick() -> None:
            nonlocal count
            with lock:
                count += 1
                done = count
            self.progress(done, total)

        return tick

    def event(self, kind: str, payload: dict[str, Any]) -> None:
        self.session.add(
            ValidationEvent(
                run_id=self.run.id,
                step=self.current_step,
                kind=kind,
                payload=payload,
            )
        )


StepFn = Callable[[StepContext], dict[str, Any]]


def _not_implemented_step(name: str) -> StepFn:
    def _fn(_ctx: StepContext) -> dict[str, Any]:
        raise NotImplementedError(f"Крок '{name}' ще не підключено")

    return _fn


STEPS: dict[str, StepFn] = {
    "ingest": run_ingest,
    "tree": run_tree,
    "chunk_index": run_chunk_index,
    "chunk_embed": run_chunk_embed,
    "extract": run_extract,
    "normalize": run_normalize,
    "ground": run_ground,
    "entities": run_entities,
    "bind": run_bind,
    "edges": run_edges,
    "validate": run_validate,
    "associate": run_associate,
    "skills": run_skills,
}


def compute_file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def get_or_create_book(session: Session, path: Path, *, title: str | None = None) -> Book:
    """Знаходить книгу за source_sha256 або створює новий запис Book."""
    resolved = path.resolve()
    sha = compute_file_sha256(resolved)
    existing = session.execute(select(Book).where(Book.source_sha256 == sha)).scalar_one_or_none()
    if existing is not None:
        # Файл міг зникнути зі старого місця: книгу обробили з хоста (CLI), а тепер
        # завантажили в контейнер. Той самий вміст за sha256 — беремо новий шлях.
        if not Path(existing.source_path).exists():
            existing.source_path = str(resolved)
            session.flush()
        return existing

    fmt = resolved.suffix.lower().lstrip(".")
    if fmt not in ("pdf", "epub"):
        raise ValueError(f"Непідтримуваний формат файлу: {fmt!r}")
    # Гонкостійко: паралельні завантаження однієї книги не дають помилки унікальності.
    session.execute(
        pg_insert(Book)
        .values(
            title=title or resolved.stem,
            source_path=str(resolved),
            source_sha256=sha,
            format=fmt,
            language="und",
        )
        .on_conflict_do_nothing(index_elements=[Book.source_sha256])
    )
    return session.execute(select(Book).where(Book.source_sha256 == sha)).scalar_one()


def create_run(session: Session, book: Book, config: RunConfig) -> PipelineRun:
    """Створює новий запис PipelineRun для книги та конфігурації."""
    run = PipelineRun(
        book_id=book.id,
        config=config.model_dump(mode="json"),
        config_hash=config_hash(config),
        status="pending",
        steps={},
    )
    session.add(run)
    session.flush()
    return run


def make_clients(
    engine: Engine,
    run_id: UUID | None,
    config: RunConfig,
    *,
    raw_clients: RawClients | None = None,
    dry_run: bool = False,
) -> Clients:
    """Будує клієнти моделей із журналом, кешем і підтримкою decision_backend."""
    factory = make_session_factory(engine)
    raw = raw_clients or (
        make_fake_raw_clients(dry_run_decision=True)
        if dry_run
        else GeminiRaw.from_env(
            concurrency=config.concurrency,
            limiter=PgTokenLimiter(engine, config.tpm_limits),
        )
    )
    clients = journaled(
        raw,
        factory,
        run_id=run_id,
        prices=config.prices,
        cache=config.cache,
        # Фейкові відповіді живуть в окремому просторі імен журналу (див. експеримент 14).
        cache_namespace="dry-run" if dry_run and raw_clients is None else None,
    )
    if config.decision_backend == "self_reported":
        clients = Clients(
            gen=clients.gen,
            dec=SelfReportedDecision(clients.gen),
            emb=clients.emb,
        )
    return clients


def run_clients_factory(engine: Engine, *, dry_run: bool = False) -> Callable[[UUID], Clients]:
    """Фабрика клієнтів для воркера: налаштування беруться з конфігу самого запуску.

    Кеш, ціни, `concurrency`, ліміти TPM і `decision_backend` — частина конфігу запуску
    (профіль, ручні правки), тож default.yaml тут не годиться.
    """

    def factory(run_id: UUID) -> Clients:
        with Session(engine) as s:
            stored = s.execute(
                select(PipelineRun.config).where(PipelineRun.id == run_id)
            ).scalar_one()
        return make_clients(engine, run_id, RunConfig.model_validate(stored), dry_run=dry_run)

    return factory


# Розклад стадій живе в `al.eta`: за ним же рахується критичний шлях прогнозу часу.
_DEFAULT_STAGES = PIPELINE_STAGES


def _step_required(cfg: RunConfig, name: str) -> bool:
    """Чи потрібен крок для статусу `done`: необов'язковий — лише з розділом у конфігу."""
    return name not in OPTIONAL_STEPS or name in cfg.steps


def _execute_step(
    engine: Engine,
    run_id: UUID,
    cfg: RunConfig,
    clients: Clients,
    registry: Mapping[str, StepFn],
    step_name: str,
    *,
    wait_batch: bool,
    steps_lock: threading.Lock,
    tracker: ProgressTracker | None = None,
) -> None:
    with steps_lock, session_scope(engine) as check_s:
        run_row = check_s.get(PipelineRun, run_id)
        assert run_row is not None
        steps_state = dict(run_row.steps or {})
        step_state = dict(steps_state.get(step_name, {}) or {})
        if step_state.get("status") == "done":
            return

    pending_job = (
        step_state.get("batch_job") if step_state.get("status") == "waiting_batch" else None
    )
    pending_phase = step_state.get("phase") if step_state.get("status") == "waiting_batch" else None
    started_at = step_state.get("started_at") or datetime.now(UTC).isoformat()
    # Трекер пише лише `progress`/`progress_seq` власними транзакціями, а сесія кроку
    # не змінює рядок запуску (ORM оновлює лише змінені поля), тож блокувань немає.
    if tracker is not None:
        tracker.step_started(step_name)
    try:
        with session_scope(engine) as step_s:
            s_run = step_s.get(PipelineRun, run_id)
            assert s_run is not None
            s_book = step_s.get(Book, s_run.book_id)
            assert s_book is not None
            ctx = StepContext(
                session=step_s,
                run=s_run,
                book=s_book,
                config=cfg,
                clients=clients,
                source_path=Path(s_book.source_path),
                current_step=step_name,
                wait_batch=wait_batch,
                pending_batch_job=pending_job,
                pending_batch_phase=pending_phase,
                tracker=tracker,
            )
            stats = registry[step_name](ctx)

        with steps_lock, session_scope(engine) as done_s:
            d_run = done_s.get(PipelineRun, run_id)
            assert d_run is not None
            updated = dict(d_run.steps or {})
            updated[step_name] = {
                "status": "done",
                "started_at": started_at,
                "finished_at": datetime.now(UTC).isoformat(),
                "error": None,
                "stats": stats,
            }
            d_run.steps = updated
        if tracker is not None:
            tracker.step_finished(step_name)
    except BatchPendingError as pending:
        with steps_lock, session_scope(engine) as wait_s:
            wait_run = wait_s.get(PipelineRun, run_id)
            if wait_run is not None:
                updated = dict(wait_run.steps or {})
                updated[step_name] = {
                    "status": "waiting_batch",
                    "started_at": started_at,
                    "updated_at": datetime.now(UTC).isoformat(),
                    "batch_job": pending.job_name,
                    "state": pending.state,
                    "phase": pending.phase,
                    "error": None,
                    "stats": {},
                }
                wait_run.steps = updated
                wait_run.status = "waiting"
        if tracker is not None:
            tracker.step_waiting(step_name, pending.state or "JOB_STATE_PENDING")
        raise
    except Exception as exc:
        with steps_lock, session_scope(engine) as err_s:
            err_run = err_s.get(PipelineRun, run_id)
            if err_run is not None:
                updated = dict(err_run.steps or {})
                updated[step_name] = {
                    "status": "failed",
                    "started_at": started_at,
                    "finished_at": datetime.now(UTC).isoformat(),
                    "error": str(exc),
                    "stats": {},
                }
                err_run.steps = updated
                err_run.status = "failed"
        if tracker is not None:
            tracker.step_failed(step_name, str(exc))
        raise


def run_pipeline(
    engine: Engine,
    run_id: UUID,
    clients_factory: Callable[[UUID], Clients],
    *,
    only: str | None = None,
    steps: Mapping[str, StepFn] | None = None,
    wait_batch: bool = True,
    stages: tuple[tuple[tuple[str, ...], ...], ...] | None = None,
    queue: bool = True,
    on_queued: Callable[[int], None] | None = None,
    tracker: ProgressTracker | None = None,
) -> PipelineRun:
    """Виконує конвеєр через чергу: поки обробляється інша книга, запуск чекає.

    У черзі запуск лишається у своєму статусі (pending/waiting); `running` він
    отримує, лише зайнявши слот. Слот звільняється після завершення, помилки або
    переходу в `waiting` (Batch API), тож очікування батчу не тримає чергу.
    """
    kwargs: dict[str, Any] = {
        "only": only,
        "steps": steps,
        "wait_batch": wait_batch,
        "stages": stages,
        "tracker": tracker,
    }
    if not queue:
        return _run_pipeline_now(engine, run_id, clients_factory, **kwargs)
    with pipeline_slot(engine, on_queued=on_queued):
        return _run_pipeline_now(engine, run_id, clients_factory, **kwargs)


def _run_pipeline_now(
    engine: Engine,
    run_id: UUID,
    clients_factory: Callable[[UUID], Clients],
    *,
    only: str | None = None,
    steps: Mapping[str, StepFn] | None = None,
    wait_batch: bool = True,
    stages: tuple[tuple[tuple[str, ...], ...], ...] | None = None,
    tracker: ProgressTracker | None = None,
) -> PipelineRun:
    """Виконує кроки конвеєра (з паралельними незалежними гілками); кожен крок — окрема транзакція."""
    registry: Mapping[str, StepFn] = steps if steps is not None else STEPS
    step_order = list(registry.keys())

    if only is not None and only not in registry:
        raise ValueError(f"Невідомий крок конвеєра: {only!r}")

    with session_scope(engine) as s:
        run = s.get(PipelineRun, run_id)
        if run is None:
            raise KeyError(f"Запуск {run_id} не знайдено")
        current_steps = dict(run.steps or {})
        cfg = RunConfig.model_validate(run.config)

        if only is not None:
            idx = step_order.index(only)
            for prev in step_order[:idx]:
                # Необов'язкові кроки (entities) нічого не дають пізнішим, тож не блокують
                # їх: старі запуски не мають статусу цих кроків (ADR-0010).
                if prev in OPTIONAL_STEPS:
                    continue
                if current_steps.get(prev, {}).get("status") != "done":
                    raise StepOrderError(
                        f"Неможливо виконати крок '{only}': попередній крок '{prev}' не завершено"
                    )
            targets = [only]
        else:
            targets = step_order

        run.status = "running"

    if tracker is not None:
        tracker.set_steps([n for n in step_order if _step_required(cfg, n)])
        tracker.run_status("running")
    clients = clients_factory(run_id)
    steps_lock = threading.Lock()

    if only is None and cfg.concurrency > 1 and (stages is not None or steps is None):
        exec_stages = stages if stages is not None else _DEFAULT_STAGES
    else:
        exec_stages = tuple(((name,),) for name in targets)

    for stage in exec_stages:
        if len(stage) == 1:
            try:
                for step_name in stage[0]:
                    _execute_step(
                        engine,
                        run_id,
                        cfg,
                        clients,
                        registry,
                        step_name,
                        wait_batch=wait_batch,
                        steps_lock=steps_lock,
                        tracker=tracker,
                    )
            except BatchPendingError:
                with session_scope(engine) as wait_s:
                    wait_run = wait_s.get(PipelineRun, run_id)
                    assert wait_run is not None
                    wait_s.flush()
                    wait_s.expunge(wait_run)
                if tracker is not None:
                    tracker.run_status("waiting")
                return wait_run
        else:

            def _run_branch(branch: tuple[str, ...]) -> None:
                for step_name in branch:
                    _execute_step(
                        engine,
                        run_id,
                        cfg,
                        clients,
                        registry,
                        step_name,
                        wait_batch=wait_batch,
                        steps_lock=steps_lock,
                        tracker=tracker,
                    )

            with ThreadPoolExecutor(max_workers=len(stage)) as pool:
                futures = [pool.submit(_run_branch, branch) for branch in stage]
                first_exc: Exception | None = None
                pending_exc: BatchPendingError | None = None
                for fut in futures:
                    try:
                        fut.result()
                    except BatchPendingError as pend:
                        if pending_exc is None:
                            pending_exc = pend
                    except Exception as exc:
                        if first_exc is None:
                            first_exc = exc
                if first_exc is not None:
                    raise first_exc
                if pending_exc is not None:
                    with session_scope(engine) as wait_s:
                        wait_run = wait_s.get(PipelineRun, run_id)
                        assert wait_run is not None
                        wait_run.status = "waiting"
                        wait_s.flush()
                        wait_s.expunge(wait_run)
                    if tracker is not None:
                        tracker.run_status("waiting")
                    return wait_run

    with session_scope(engine) as final_s:
        f_run = final_s.get(PipelineRun, run_id)
        assert f_run is not None
        f_book = final_s.get(Book, f_run.book_id)
        assert f_book is not None
        steps_state = dict(f_run.steps or {})
        all_done = all(
            steps_state.get(name, {}).get("status") == "done"
            for name in step_order
            if _step_required(cfg, name)
        )
        if all_done:
            f_run.status = "done"
            if f_book.active_run_id is None:
                f_book.active_run_id = f_run.id
        else:
            f_run.status = "pending"
        final_s.flush()
        final_s.expunge(f_run)
    if f_run.status == "done":
        record_observation(engine, run_id)
    if tracker is not None:
        tracker.run_status(f_run.status)
    return f_run


def list_pipeline_step_names() -> tuple[str, ...]:
    return PIPELINE_STEPS
