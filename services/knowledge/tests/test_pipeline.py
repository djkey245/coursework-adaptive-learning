"""Тести контролера конвеєра: контрольні точки, відкат, порядок, active_run_id."""

from __future__ import annotations

import pytest
from sqlalchemy import Engine, select

from al.config import load_config
from al.db.models import Book, LlmCall, Page, PipelineRun
from al.db.session import session_scope
from al.llm.base import CallMeta, LlmError, RawClients, RawResult, YesNo
from al.llm.fakes import FakeDecision, FakeEmbedding, FakeGenerative
from al.pipeline import StepContext, StepOrderError, create_run, make_clients, run_pipeline


def _create_book_and_run(engine: Engine, sha: str):
    cfg = load_config()
    with session_scope(engine) as s:
        book = Book(
            title="Тестова книга",
            source_path="/tmp/test.pdf",
            source_sha256=sha,
            format="pdf",
            language="uk",
        )
        s.add(book)
        s.flush()
        run = create_run(s, book, cfg)
        return book.id, run.id, cfg


def test_pipeline_success_and_active_run(clean_db: Engine) -> None:
    book_id, run1_id, cfg = _create_book_and_run(clean_db, "sha-pipe-1")

    def s1(ctx: StepContext) -> dict:
        ctx.session.add(Page(run_id=ctx.run.id, page_no=1, text="Стор 1"))
        return {"pages": 1}

    def s2(_ctx: StepContext) -> dict:
        return {"ok": True}

    def s3(_ctx: StepContext) -> dict:
        return {"ok": True}

    steps = {"s1": s1, "s2": s2, "s3": s3}
    res1 = run_pipeline(
        clean_db,
        run1_id,
        lambda rid: make_clients(clean_db, rid, cfg, dry_run=True),
        steps=steps,
    )
    assert res1.status == "done"
    assert all(res1.steps[k]["status"] == "done" for k in ("s1", "s2", "s3"))

    with session_scope(clean_db) as s:
        book = s.get(Book, book_id)
        assert book is not None
        assert book.active_run_id == run1_id

        # Другий успішний запуск не перезаписує active_run_id
        run2 = create_run(s, book, cfg)
        run2_id = run2.id

    res2 = run_pipeline(
        clean_db,
        run2_id,
        lambda rid: make_clients(clean_db, rid, cfg, dry_run=True),
        steps=steps,
    )
    assert res2.status == "done"
    with session_scope(clean_db) as s:
        book = s.get(Book, book_id)
        assert book is not None
        assert book.active_run_id == run1_id


def test_pipeline_rollback_and_cache_on_retry(clean_db: Engine) -> None:
    """Review Focus 4: падіння на 3-му виклику відкочує крок, а повтор використовує кеш."""
    _book_id, run_id, cfg = _create_book_and_run(clean_db, "sha-pipe-fail")

    call_counter = 0

    class _FlakyDecision(FakeDecision):
        def yes_no(self, context, questions, *, model, meta) -> RawResult[list[YesNo]]:
            nonlocal call_counter
            call_counter += 1
            if call_counter == 3:
                raise LlmError("Мережевий збій на 3-му виклику")
            return super().yes_no(context, questions, model=model, meta=meta)

    def s1(ctx: StepContext) -> dict:
        ctx.session.add(Page(run_id=ctx.run.id, page_no=1, text="Крок 1"))
        return {"p": 1}

    def s2(ctx: StepContext) -> dict:
        # Запис у БД в кроці 2 має відкотитися при помилці
        ctx.session.add(Page(run_id=ctx.run.id, page_no=2, text="Крок 2 тимчасовий"))
        meta = CallMeta(step="s2", role="verifier")
        for i in range(3):
            ctx.clients.dec.yes_no(f"ctx-{i}", [f"q-{i}"], model="gemini-decision-1", meta=meta)
        return {"calls": 3}

    def s3(_ctx: StepContext) -> dict:
        return {"done": True}

    steps = {"s1": s1, "s2": s2, "s3": s3}
    flaky_raw = RawClients(gen=FakeGenerative(), dec=_FlakyDecision(), emb=FakeEmbedding())

    with pytest.raises(LlmError):
        run_pipeline(
            clean_db,
            run_id,
            lambda rid: make_clients(clean_db, rid, cfg, raw_clients=flaky_raw),
            steps=steps,
        )

    with session_scope(clean_db) as s:
        run = s.get(PipelineRun, run_id)
        assert run is not None
        assert run.status == "failed"
        assert run.steps["s1"]["status"] == "done"
        assert run.steps["s2"]["status"] == "failed"
        assert "3-му виклику" in run.steps["s2"]["error"]
        pages = s.execute(select(Page).where(Page.run_id == run_id)).scalars().all()
        assert [p.page_no for p in pages] == [1]  # Крок 2 відкочено!

    # Повторний запуск з робочим фейком: перші 2 виклики беруться з кешу, фейк бачить лише 1 новий!
    working_dec = FakeDecision(lambda _c, _q: 0.9)
    working_raw = RawClients(gen=FakeGenerative(), dec=working_dec, emb=FakeEmbedding())
    res = run_pipeline(
        clean_db,
        run_id,
        lambda rid: make_clients(clean_db, rid, cfg, raw_clients=working_raw),
        steps=steps,
    )
    assert res.status == "done"
    assert len(working_dec.calls) == 1

    with session_scope(clean_db) as s:
        pages = s.execute(select(Page).where(Page.run_id == run_id)).scalars().all()
        assert sorted(p.page_no for p in pages) == [1, 2]
        cached_count = (
            s.execute(select(LlmCall).where(LlmCall.run_id == run_id, LlmCall.cached.is_(True)))
            .scalars()
            .all()
        )
        assert len(cached_count) == 2


def test_pipeline_step_order_error(clean_db: Engine) -> None:
    _book_id, run_id, cfg = _create_book_and_run(clean_db, "sha-pipe-order")
    steps = {
        "s1": lambda _c: {},
        "s2": lambda _c: {},
        "s3": lambda _c: {},
    }
    import pytest

    with pytest.raises(StepOrderError):
        run_pipeline(
            clean_db,
            run_id,
            lambda rid: make_clients(clean_db, rid, cfg, dry_run=True),
            only="s3",
            steps=steps,
        )


def test_pipeline_waiting_batch_pause_and_resume(clean_db: Engine) -> None:
    from al.llm.base import BatchPendingError

    _book_id, run_id, cfg = _create_book_and_run(clean_db, "sha-pipe-batch")
    calls: list[tuple[bool, str | None]] = []

    def s1(_ctx: StepContext) -> dict:
        return {"ok": True}

    def s2(ctx: StepContext) -> dict:
        calls.append((ctx.wait_batch, ctx.pending_batch_job))
        if not ctx.wait_batch:
            raise BatchPendingError("batches/job-42", "JOB_STATE_RUNNING", phase="generate")
        assert ctx.pending_batch_job == "batches/job-42"
        assert ctx.pending_batch_phase == "generate"
        return {"resumed": True}

    steps = {"s1": s1, "s2": s2}
    paused = run_pipeline(
        clean_db,
        run_id,
        lambda rid: make_clients(clean_db, rid, cfg, dry_run=True),
        steps=steps,
        wait_batch=False,
    )
    assert paused.status == "waiting"
    assert paused.steps["s1"]["status"] == "done"
    assert paused.steps["s2"]["status"] == "waiting_batch"
    assert paused.steps["s2"]["batch_job"] == "batches/job-42"
    assert paused.steps["s2"]["phase"] == "generate"

    resumed = run_pipeline(
        clean_db,
        run_id,
        lambda rid: make_clients(clean_db, rid, cfg, dry_run=True),
        steps=steps,
        wait_batch=True,
    )
    assert resumed.status == "done"
    assert resumed.steps["s2"]["status"] == "done"
    assert calls == [(False, None), (True, "batches/job-42")]


def test_pipeline_parallel_branches_concurrent_and_safe(clean_db: Engine) -> None:
    import threading
    import time

    _book_id, run_id, cfg = _create_book_and_run(clean_db, "sha-pipe-parallel")
    cfg.concurrency = 8
    barrier = threading.Barrier(3, timeout=3.0)
    trace: list[str] = []
    trace_lock = threading.Lock()

    def s1(_ctx: StepContext) -> dict:
        return {"ok": True}

    def b1(_ctx: StepContext) -> dict:
        barrier.wait()
        with trace_lock:
            trace.append("b1")
        return {"branch": 1}

    def b2a(_ctx: StepContext) -> dict:
        barrier.wait()
        time.sleep(0.02)
        with trace_lock:
            trace.append("b2a")
        return {"branch": "2a"}

    def b2b(_ctx: StepContext) -> dict:
        with trace_lock:
            assert "b2a" in trace
            trace.append("b2b")
        return {"branch": "2b"}

    def b3(_ctx: StepContext) -> dict:
        barrier.wait()
        with trace_lock:
            trace.append("b3")
        return {"branch": 3}

    def s_last(_ctx: StepContext) -> dict:
        assert set(trace) == {"b1", "b2a", "b2b", "b3"}
        return {"done": True}

    steps = {"s1": s1, "b1": b1, "b2a": b2a, "b2b": b2b, "b3": b3, "s_last": s_last}
    stages = ((("s1",),), (("b1",), ("b2a", "b2b"), ("b3",)), (("s_last",),))
    finished = run_pipeline(
        clean_db,
        run_id,
        lambda rid: make_clients(clean_db, rid, cfg, dry_run=True),
        steps=steps,
        stages=stages,
    )
    assert finished.status == "done"
    assert all(finished.steps[name]["status"] == "done" for name in steps)
    assert trace.index("b2a") < trace.index("b2b")


def test_ground_runs_before_steps_that_read_units() -> None:
    """`ground` відхиляє ОЗ; bind/edges/validate читають лише невідхилені — тож ground іде раніше."""
    from al.config import PIPELINE_STEPS
    from al.pipeline import _DEFAULT_STAGES, STEPS

    for order in (list(PIPELINE_STEPS), list(STEPS)):
        for later in ("bind", "edges", "validate"):
            assert order.index("ground") < order.index(later)

    flat = [step for stage in _DEFAULT_STAGES for branch in stage for step in branch]
    assert sorted(flat) == sorted(PIPELINE_STEPS)
    ground_stage = next(i for i, st in enumerate(_DEFAULT_STAGES) if any("ground" in b for b in st))
    for later in ("bind", "edges", "validate"):
        later_stage = next(i for i, st in enumerate(_DEFAULT_STAGES) if any(later in b for b in st))
        assert ground_stage < later_stage


def _stub_registry() -> dict:
    """Реєстр кроків як у STEPS: усі кроки — заглушки, крім справжнього `entities`."""
    from al.pipeline import STEPS

    def _stub(_ctx: StepContext) -> dict:
        return {"ok": True}

    return {name: (fn if name == "entities" else _stub) for name, fn in STEPS.items()}


def _run_without_entities_section(engine: Engine, sha: str):
    import yaml

    from al.config import RunConfig, default_config_path

    raw = yaml.safe_load(default_config_path().read_text(encoding="utf-8"))
    raw["steps"].pop("entities", None)
    # Старий конфіг: без розділу entities і без згадок у extract (extract@v8).
    raw["steps"]["extract"]["params"].pop("entities", None)
    raw["steps"]["extract"]["prompt"] = "extract@v8"
    cfg = RunConfig.model_validate(raw)
    with session_scope(engine) as s:
        book = Book(
            title="Стара книга",
            source_path="/tmp/old.pdf",
            source_sha256=sha,
            format="pdf",
            language="uk",
        )
        s.add(book)
        s.flush()
        run = create_run(s, book, cfg)
        return run.id, cfg


def test_full_pipeline_without_entities_section(clean_db: Engine) -> None:
    """Старий конфіг без розділу `entities`: конвеєр доходить до кінця, крок пропущено."""
    from al.config import PIPELINE_STEPS
    from al.pipeline import _DEFAULT_STAGES, STEPS

    assert "entities" in PIPELINE_STEPS
    assert list(STEPS) == list(PIPELINE_STEPS)
    run_id, cfg = _run_without_entities_section(clean_db, "sha-no-entities")
    res = run_pipeline(
        clean_db,
        run_id,
        lambda rid: make_clients(clean_db, rid, cfg, dry_run=True),
        steps=_stub_registry(),
        stages=_DEFAULT_STAGES,
        queue=False,
    )
    assert res.status == "done"
    assert res.steps["entities"]["status"] == "done"
    assert res.steps["entities"]["stats"] == {"skipped": True}


def test_old_run_without_entities_status_not_blocked(clean_db: Engine) -> None:
    """Старий запуск без статусу `entities`: `al step` пізнішого кроку не падає на порядку."""
    from al.config import PIPELINE_STEPS

    run_id, cfg = _run_without_entities_section(clean_db, "sha-old-run")
    old_steps = [s for s in PIPELINE_STEPS if s != "entities"]
    with session_scope(clean_db) as s:
        run = s.get(PipelineRun, run_id)
        assert run is not None
        run.steps = {name: {"status": "done"} for name in old_steps if name != "associate"}
    res = run_pipeline(
        clean_db,
        run_id,
        lambda rid: make_clients(clean_db, rid, cfg, dry_run=True),
        only="associate",
        steps=_stub_registry(),
        queue=False,
    )
    assert res.steps["associate"]["status"] == "done"
    assert "entities" not in res.steps
    assert res.status == "done"


def test_entities_runs_after_ground_in_stages() -> None:
    from al.config import PIPELINE_STEPS
    from al.pipeline import _DEFAULT_STAGES

    assert PIPELINE_STEPS.index("entities") == PIPELINE_STEPS.index("ground") + 1
    branch = next(b for st in _DEFAULT_STAGES for b in st if "entities" in b)
    assert branch == ("extract", "normalize", "ground", "entities")
