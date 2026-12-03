"""Тести прогресу: модель події, ProgressTracker і гачки конвеєра."""

from __future__ import annotations

import threading
from typing import Any

import pytest
from sqlalchemy import Engine

from al.config import PIPELINE_STEPS, load_config
from al.db.models import Book, PipelineRun, Sphere, Unit
from al.db.session import session_scope
from al.parallel import pmap
from al.pipeline import StepContext, create_run, make_clients, run_pipeline
from al.progress import STAGE_OF_STEP, ProgressTracker, RunProgress, queue_position


def _new_run(engine: Engine, sha: str, *, api: bool = False):
    cfg = load_config()
    with session_scope(engine) as s:
        book = Book(
            title="Книга",
            source_path="/tmp/p.pdf",
            source_sha256=sha,
            format="pdf",
            language="uk",
        )
        s.add(book)
        s.flush()
        run = create_run(s, book, cfg)
        if api:
            run.profile = {"value": "default", "source": "api"}
        return run.id, cfg


def _db_progress(engine: Engine, run_id) -> tuple[int, dict[str, Any]]:
    with session_scope(engine) as s:
        run = s.get(PipelineRun, run_id)
        assert run is not None
        return run.progress_seq, dict(run.progress)


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def test_stage_mapping_covers_all_steps() -> None:
    assert set(STAGE_OF_STEP) == set(PIPELINE_STEPS)
    assert STAGE_OF_STEP["extract"] == "knowledge"
    assert STAGE_OF_STEP["entities"] == "evidence"
    assert STAGE_OF_STEP["associate"] == "links"


def test_tracker_seq_monotonic_and_snapshot_persisted(clean_db: Engine) -> None:
    run_id, _ = _new_run(clean_db, "sha-prog-1")
    events: list[RunProgress] = []
    tr = ProgressTracker(clean_db, run_id, sink=events.append)
    tr.run_status("running")
    tr.step_started("ingest")
    tr.step_finished("ingest")
    assert [e.seq for e in events] == [1, 2, 3]
    seq, snap = _db_progress(clean_db, run_id)
    assert seq == 3
    assert snap["seq"] == 3
    assert snap["run_id"] == str(run_id)
    assert snap["status"] == "running"


def test_tracker_throttles_step_progress(clean_db: Engine) -> None:
    run_id, _ = _new_run(clean_db, "sha-prog-2")
    clock = FakeClock()
    events: list[RunProgress] = []
    tr = ProgressTracker(clean_db, run_id, sink=events.append, min_interval=2.0, clock=clock)
    tr.step_started("extract")
    n0 = len(events)
    for i in range(5):
        tr.step_progress("extract", i, 10)
        clock.now += 0.2
    assert len(events) == n0 + 1
    clock.now += 2.0
    tr.step_progress("extract", 9, 10)
    assert len(events) == n0 + 2
    assert events[-1].active[0].done == 9
    tr.step_finished("extract")
    assert len(events) == n0 + 3


def test_tracker_parallel_active_steps(clean_db: Engine) -> None:
    run_id, _ = _new_run(clean_db, "sha-prog-3")
    tr = ProgressTracker(clean_db, run_id)
    tr.step_started("extract")
    tr.step_started("chunk_embed")
    snap = tr.snapshot()
    assert {a.step for a in snap.active} == {"extract", "chunk_embed"}
    assert snap.stage == "structure"
    tr.step_finished("chunk_embed")
    assert tr.snapshot().stage == "knowledge"
    tr.step_finished("extract")
    assert tr.snapshot().stage == "knowledge"  # останній завершений крок


def test_tracker_sink_exception_swallowed(clean_db: Engine) -> None:
    run_id, _ = _new_run(clean_db, "sha-prog-4")

    def boom(_e: RunProgress) -> None:
        raise RuntimeError("sink впав")

    tr = ProgressTracker(clean_db, run_id, sink=boom)
    tr.step_started("ingest")
    seq, snap = _db_progress(clean_db, run_id)
    assert seq == 1
    assert snap["active"][0]["step"] == "ingest"


def test_queue_position(clean_db: Engine) -> None:
    first, _ = _new_run(clean_db, "sha-q-1", api=True)
    second, _ = _new_run(clean_db, "sha-q-2", api=True)
    with session_scope(clean_db) as s:
        assert queue_position(s, first) == 1
        assert queue_position(s, second) == 2
        run = s.get(PipelineRun, first)
        assert run is not None
        run.status = "running"
    with session_scope(clean_db) as s:
        assert queue_position(s, first) is None
        assert queue_position(s, second) == 1
    snap = ProgressTracker(clean_db, second).snapshot()
    assert snap.status == "pending"
    assert snap.queue_position == 1


def test_pmap_progress_counter_threadsafe(clean_db: Engine) -> None:
    """`ctx.progress_counter` лічить усі елементи з потоків пулу."""
    run_id, cfg = _new_run(clean_db, "sha-prog-5")
    tr = ProgressTracker(clean_db, run_id, min_interval=0.0)
    ctx = _make_ctx(clean_db, run_id, cfg, tr)
    tr.step_started("extract")
    pmap(lambda x: x, list(range(20)), 4, on_done=ctx.progress_counter(20))
    snap = tr.snapshot()
    assert snap.active[0].done == 20
    assert snap.active[0].total == 20


def _make_ctx(engine: Engine, run_id, cfg, tracker) -> StepContext:
    with session_scope(engine) as s:
        run = s.get(PipelineRun, run_id)
        book = s.get(Book, run.book_id)
        s.expunge_all()
    return StepContext(
        session=None,  # type: ignore[arg-type]
        run=run,
        book=book,
        config=cfg,
        clients=None,  # type: ignore[arg-type]
        source_path=None,  # type: ignore[arg-type]
        current_step="extract",
        tracker=tracker,
    )


def test_run_pipeline_reports_to_tracker(clean_db: Engine) -> None:
    run_id, cfg = _new_run(clean_db, "sha-prog-6")
    events: list[RunProgress] = []
    seen_in_step: list[int] = []

    def s1(ctx: StepContext) -> dict:
        # Крок кличе прогрес з потоків пулу, поки сесія кроку відкрита: без блокувань.
        pmap(lambda x: x, list(range(8)), 4, on_done=ctx.progress_counter(8))
        ctx.progress(8, 8)
        seen_in_step.append(_db_progress(clean_db, run_id)[0])
        return {"ok": True}

    def s2(_ctx: StepContext) -> dict:
        return {"ok": True}

    tracker = ProgressTracker(clean_db, run_id, sink=events.append, min_interval=0.0)
    res = run_pipeline(
        clean_db,
        run_id,
        lambda rid: make_clients(clean_db, rid, cfg, dry_run=True),
        steps={"s1": s1, "s2": s2},
        queue=False,
        tracker=tracker,
    )
    assert res.status == "done"
    assert events[0].status == "running"
    assert events[-1].status == "done"
    assert events[-1].steps_done == events[-1].step_count == 2
    assert [e.seq for e in events] == sorted(e.seq for e in events)
    assert seen_in_step and seen_in_step[0] >= 2
    # Конвеєр не затирає прогрес власними оновленнями рядка.
    seq, snap = _db_progress(clean_db, run_id)
    assert seq == events[-1].seq
    assert snap["status"] == "done"


def test_failed_step_reports_error(clean_db: Engine) -> None:
    run_id, cfg = _new_run(clean_db, "sha-prog-7")
    events: list[RunProgress] = []

    def ok(_ctx: StepContext) -> dict:
        return {}

    def bad(_ctx: StepContext) -> dict:
        raise RuntimeError("бум")

    tracker = ProgressTracker(clean_db, run_id, sink=events.append)
    try:
        run_pipeline(
            clean_db,
            run_id,
            lambda rid: make_clients(clean_db, rid, cfg, dry_run=True),
            steps={"ok": ok, "bad": bad},
            queue=False,
            tracker=tracker,
        )
    except RuntimeError:
        pass
    else:
        raise AssertionError("очікували RuntimeError")
    last = events[-1]
    assert last.status == "failed"
    assert last.error is not None
    assert last.error.step == "bad"
    assert last.error.retryable is True
    assert "бум" in last.error.message


def test_tracker_threads_hammer(clean_db: Engine) -> None:
    run_id, _ = _new_run(clean_db, "sha-prog-8")
    tr = ProgressTracker(clean_db, run_id, min_interval=0.0)
    tr.step_started("extract")

    def work() -> None:
        for i in range(10):
            tr.step_progress("extract", i, 10)

    threads = [threading.Thread(target=work) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    seq, snap = _db_progress(clean_db, run_id)
    assert seq == snap["seq"] == 41


def test_queue_position_ignores_cli_and_intake_runs(clean_db: Engine) -> None:
    from datetime import UTC, datetime, timedelta

    cli, _ = _new_run(clean_db, "sha-q-cli")  # profile {} — CLI/intake, воркер не бере
    stuck, _ = _new_run(clean_db, "sha-q-stuck", api=True)
    mine, _ = _new_run(clean_db, "sha-q-mine", api=True)
    with session_scope(clean_db) as s:
        run = s.get(PipelineRun, stuck)
        assert run is not None
        run.claimed_by = "api-intake"
        run.lease_until = datetime.now(UTC) + timedelta(seconds=300)
    with session_scope(clean_db) as s:
        assert queue_position(s, mine) == 1
        assert queue_position(s, cli) is not None  # власна позиція не змінюється


# --- лічильники й відлік часу ---


def _set_run(engine: Engine, run_id, **fields: Any) -> None:
    with session_scope(engine) as s:
        run = s.get(PipelineRun, run_id)
        assert run is not None
        for k, v in fields.items():
            setattr(run, k, v)


def test_eta_running_is_observed_and_slow_steps_raise_it(clean_db: Engine) -> None:
    run_id, _ = _new_run(clean_db, "sha-eta-1")
    _set_run(clean_db, run_id, eta_inputs={"chars": 1_000_000, "parse_seconds": 2.0})
    tracker = ProgressTracker(clean_db, run_id)
    tracker.set_steps(["ingest", "tree", "extract"])
    tracker.run_status("running")
    start = tracker.snapshot().eta
    assert start is not None and start.basis == "estimate" and start.seconds_left
    # Кроки пише конвеєр: ingest — 2 с, tree — 60 с (у плані ≈6 с, удесятеро повільніше).
    done = {
        "ingest": ("2026-11-30T09:00:00+00:00", "2026-11-30T09:00:02+00:00"),
        "tree": ("2026-11-30T09:00:02+00:00", "2026-11-30T09:01:02+00:00"),
    }
    steps = {k: {"status": "done", "started_at": a, "finished_at": b} for k, (a, b) in done.items()}
    _set_run(clean_db, run_id, steps=steps, progress={})  # без попереднього ETA — без згладжування
    fresh = ProgressTracker(clean_db, run_id)
    fresh.set_steps(["ingest", "tree", "extract"])
    fresh.run_status("running")
    eta = fresh.snapshot().eta
    assert eta is not None and eta.basis == "observed"
    assert eta.seconds_left is not None and eta.seconds_left > start.seconds_left


def test_eta_smoothing_survives_new_tracker(clean_db: Engine) -> None:
    run_id, _ = _new_run(clean_db, "sha-eta-s")
    _set_run(clean_db, run_id, eta_inputs={"chars": 1_000_000})
    first = ProgressTracker(clean_db, run_id)
    first.set_steps(["ingest", "tree", "extract"])
    first.run_status("running")
    shown = first.snapshot().eta
    assert shown is not None and shown.seconds_left is not None
    # Повтор воркера: новий трекер бачить менший обсяг, але ETA не падає стрибком.
    _set_run(clean_db, run_id, eta_inputs={"chars": 1_000})
    second = ProgressTracker(clean_db, run_id)
    second.set_steps(["ingest", "tree", "extract"])
    second.run_status("running")
    again = second.snapshot().eta
    assert again is not None and again.seconds_left is not None
    assert again.seconds_left >= shown.seconds_left * 0.7 - 6


def test_eta_waiting_has_batch_estimate(clean_db: Engine) -> None:
    run_id, _ = _new_run(clean_db, "sha-eta-2")
    _set_run(clean_db, run_id, expected_seconds=60.0, eta_inputs={"chars": 300_000})
    tracker = ProgressTracker(clean_db, run_id)
    tracker.run_status("waiting")
    eta = tracker.snapshot().eta
    assert eta is not None
    assert eta.basis == "batch"
    assert eta.seconds_left is not None and eta.seconds_left > 0


def test_observation_recorded_and_used_for_calibration(clean_db: Engine) -> None:
    from al.eta_history import load_calibration, record_observation

    run_id, _ = _new_run(clean_db, "sha-eta-obs")
    _set_run(
        clean_db,
        run_id,
        status="done",
        eta_inputs={"chars": 1_000_000},
        steps={
            "tree": {
                "status": "done",
                "started_at": "2026-11-30T09:00:00+00:00",
                "finished_at": "2026-11-30T09:01:00+00:00",
            }
        },
    )
    record_observation(clean_db, run_id)
    with session_scope(clean_db) as s:
        run = s.get(PipelineRun, run_id)
        assert run is not None and run.eta_inputs is not None
        factor = run.eta_inputs["observed"]["step_factor"]["tree"]
        assert factor == pytest.approx(10.0)  # tree у плані — 6 с
        assert run.eta_inputs["chars"] == 1_000_000
        cal = load_calibration(s)
        assert cal.step_factor["tree"] == pytest.approx(10.0)
        assert load_calibration(s, exclude=run_id).step_factor == {}


def test_starts_in_sums_runs_ahead(clean_db: Engine) -> None:
    ids = []
    for i, secs in enumerate((100.0, 50.0, 30.0)):
        run_id, _ = _new_run(clean_db, f"sha-eta-q{i}", api=True)
        _set_run(clean_db, run_id, expected_seconds=secs)
        ids.append(run_id)
    tracker = ProgressTracker(clean_db, ids[2])
    eta = tracker.snapshot().eta
    assert eta is not None
    assert eta.starts_in == 150
    assert eta.seconds_left == 30
    first = ProgressTracker(clean_db, ids[0]).snapshot().eta
    assert first is not None and first.starts_in == 0


def test_eta_without_expected_seconds_does_not_fail(clean_db: Engine) -> None:
    run_id, _ = _new_run(clean_db, "sha-eta-3", api=True)
    eta = ProgressTracker(clean_db, run_id).snapshot().eta
    assert eta is not None
    assert eta.starts_in == 0


def test_counts_after_normalize(clean_db: Engine) -> None:
    run_id, _ = _new_run(clean_db, "sha-cnt-1")
    with session_scope(clean_db) as s:
        sphere = Sphere(run_id=run_id, name="С", description="Опис", language="uk", book_order=0)
        s.add(sphere)
        s.flush()
        s.add_all(
            Unit(
                run_id=run_id,
                sphere_id=sphere.id,
                type="fact",
                text=f"Факт {i}",
                language="uk",
                quote="цитата",
            )
            for i in range(3)
        )
    events: list[RunProgress] = []
    tracker = ProgressTracker(clean_db, run_id, sink=events.append)
    tracker.step_finished("normalize")
    counts = events[-1].counts
    assert counts is not None
    assert counts.spheres == 1
    assert counts.units == 3
    dumped = events[-1].model_dump(mode="json")["counts"]
    assert "associations" not in dumped
