"""Тести кроку skills: навички книги (спека B2 частина 2, §4.1)."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from pathlib import Path

import pytest
import yaml
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from al.config import PIPELINE_STEPS, RunConfig, default_config_path, load_config
from al.db.models import Book, DocNode, PipelineRun, Skill, SkillSphere, Sphere
from al.db.session import session_scope
from al.llm.base import Clients
from al.llm.fakes import FakeDecision, FakeEmbedding
from al.pipeline import _DEFAULT_STAGES, STEPS, StepContext, create_run, make_clients, run_pipeline
from al.progress import ProgressTracker, RunProgress
from al.steps.skills import SkillOut, SkillsInvalid, SkillsOut, run_skills


class _Gen:
    """Фейковий генератор: віддає заготовлені `SkillsOut` по черзі й пам'ятає промпти."""

    def __init__(self, *outs: SkillsOut) -> None:
        self.outs = list(outs)
        self.prompts: list[str] = []

    def generate(self, prompt, schema, *, model, meta, thinking=None):  # type: ignore[no-untyped-def]
        self.prompts.append(prompt)
        return self.outs.pop(0)

    def generate_batch(self, *a, **kw):  # type: ignore[no-untyped-def]
        raise AssertionError("batch не використовується")


@dataclass
class _Ctx:
    session: Session
    run: PipelineRun
    book: Book
    config: RunConfig
    clients: Clients
    source_path: Path = Path("/tmp/skills.pdf")


def _good(n: int, spheres: int = 8) -> SkillsOut:
    return SkillsOut(
        skills=[
            SkillOut(
                name=f"Навичка {i}",
                description=f"Опис {i}.",
                sphere_refs=[(i + j) % spheres + 1 for j in range(3)],
            )
            for i in range(n)
        ]
    )


def _setup(db: Session, n_spheres: int = 8) -> tuple[Book, PipelineRun, list[Sphere]]:
    book = Book(
        title="Книга",
        source_path="/tmp/skills.pdf",
        source_sha256=f"sk-{uuid.uuid4().hex}",
        format="pdf",
        language="uk",
    )
    db.add(book)
    db.flush()
    run = PipelineRun(book_id=book.id, config={}, config_hash="h", status="running", profile={})
    db.add(run)
    db.flush()
    node = DocNode(
        run_id=run.id,
        level=1,
        ordinal=0,
        title="Розділ Один",
        page_start=1,
        page_end=1,
        char_start=0,
        char_end=100,
        path="Книга > Розділ Один",
    )
    db.add(node)
    db.flush()
    spheres = [
        Sphere(
            run_id=run.id,
            name=f"Сфера {i + 1}",
            description="Опис сфери",
            language="uk",
            doc_node_id=node.id,
            book_order=i,
        )
        for i in range(n_spheres)
    ]
    db.add_all(spheres)
    db.flush()
    return book, run, spheres


def _ctx(db: Session, book: Book, run: PipelineRun, gen: _Gen) -> _Ctx:
    clients = Clients(gen=gen, dec=FakeDecision(), emb=FakeEmbedding())  # type: ignore[arg-type]
    return _Ctx(session=db, run=run, book=book, config=load_config(), clients=clients)


def test_skills_written_and_linked(db_session: Session) -> None:
    book, run, spheres = _setup(db_session)
    out = _good(6)
    gen = _Gen(out)
    stats = run_skills(_ctx(db_session, book, run, gen))  # type: ignore[arg-type]
    db_session.flush()

    rows = (
        db_session.execute(select(Skill).where(Skill.run_id == run.id).order_by(Skill.ordinal))
        .scalars()
        .all()
    )
    assert [r.ordinal for r in rows] == list(range(6))
    assert [r.name for r in rows] == [s.name for s in out.skills]
    for row, sk in zip(rows, out.skills, strict=True):
        linked = set(
            db_session.execute(
                select(SkillSphere.sphere_id).where(SkillSphere.skill_id == row.id)
            ).scalars()
        )
        assert linked == {spheres[r - 1].id for r in sk.sphere_refs}
    assert stats["skills"] == 6
    assert stats["retries"] == 0
    assert 0 < float(stats["spheres_covered_share"]) <= 1  # type: ignore[arg-type]
    assert "1. [Розділ Один] Сфера 1" in gen.prompts[0]


def test_skills_retry_once_then_ok(db_session: Session) -> None:
    book, run, _ = _setup(db_session)
    bad = _good(5)
    bad.skills[0].sphere_refs = [1, 2, 999]
    gen = _Gen(bad, _good(5))
    stats = run_skills(_ctx(db_session, book, run, gen))  # type: ignore[arg-type]
    assert stats["retries"] == 1
    assert len(gen.prompts) == 2
    assert "999" in gen.prompts[1]
    assert "999" not in gen.prompts[0]


def test_skills_invalid_twice_keeps_valid_ones(db_session: Session) -> None:
    """Дві невалідні відповіді: лишаються валідні навички кращої, обробка не падає."""
    book, run, _ = _setup(db_session)
    first = _good(6)
    first.skills[2].sphere_refs = [1, 2]
    retry = _good(6)
    retry.skills[2].sphere_refs = [1, 1, 999]
    retry.skills[4].name = retry.skills[0].name
    gen = _Gen(first, retry)
    stats = run_skills(_ctx(db_session, book, run, gen))  # type: ignore[arg-type]
    assert stats["skills"] == 5
    assert stats["dropped"] == 1
    names = db_session.execute(select(Skill.name).order_by(Skill.ordinal)).scalars().all()
    assert "Навичка 2" not in names
    assert len(names) == 5


def test_skills_too_few_twice_still_written(db_session: Session) -> None:
    book, run, _ = _setup(db_session)
    gen = _Gen(_good(3), _good(3))
    stats = run_skills(_ctx(db_session, book, run, gen))  # type: ignore[arg-type]
    assert stats["skills"] == 3


def test_skills_nothing_valid_twice_raises(db_session: Session) -> None:
    book, run, _ = _setup(db_session)
    bad = _good(5)
    for sk in bad.skills:
        sk.sphere_refs = [1, 2]
    gen = _Gen(bad, bad)
    with pytest.raises(SkillsInvalid) as exc:
        run_skills(_ctx(db_session, book, run, gen))  # type: ignore[arg-type]
    assert "щонайменше 3 різних сфер" in str(exc.value)
    assert db_session.execute(select(func.count()).select_from(Skill)).scalar_one() == 0


def test_skills_idempotent(db_session: Session) -> None:
    book, run, _ = _setup(db_session)
    run_skills(_ctx(db_session, book, run, _Gen(_good(6))))  # type: ignore[arg-type]
    db_session.flush()
    run_skills(_ctx(db_session, book, run, _Gen(_good(6))))  # type: ignore[arg-type]
    db_session.flush()
    count = db_session.execute(
        select(func.count()).select_from(Skill).where(Skill.run_id == run.id)
    ).scalar_one()
    assert count == 6


def test_skills_ignores_merged_and_rejected_spheres(db_session: Session) -> None:
    book, run, spheres = _setup(db_session, 8)
    spheres[1].merged_into = spheres[0].id
    spheres[2].status = "rejected"
    db_session.flush()
    gen = _Gen(_good(5, 6))
    run_skills(_ctx(db_session, book, run, gen))  # type: ignore[arg-type]
    prompt = gen.prompts[0]
    assert "Сфера 2 —" not in prompt
    assert "Сфера 3 —" not in prompt
    assert len(re.findall(r"^\d+\. \[", prompt, flags=re.MULTILINE)) == 6


def test_skills_profile_hint_in_prompt(db_session: Session) -> None:
    book, run, _ = _setup(db_session)
    run.profile = {"value": "humanities"}
    gen = _Gen(_good(5))
    run_skills(_ctx(db_session, book, run, gen))  # type: ignore[arg-type]
    assert "Пояснюю причини" in gen.prompts[0]


# --- інтеграція з конвеєром ---


def _stub_registry(real: dict) -> dict:
    def _stub(_ctx: StepContext) -> dict:
        return {"ok": True}

    return {name: real.get(name, _stub) for name in STEPS}


def _make_run(engine: Engine, cfg: RunConfig, sha: str, n_spheres: int = 8) -> uuid.UUID:
    with session_scope(engine) as s:
        book = Book(
            title="Книга",
            source_path="/tmp/skills.pdf",
            source_sha256=sha,
            format="pdf",
            language="uk",
        )
        s.add(book)
        s.flush()
        run = create_run(s, book, cfg)
        run_id = run.id
        node = DocNode(
            run_id=run_id,
            level=1,
            ordinal=0,
            title="Розділ",
            page_start=1,
            page_end=1,
            char_start=0,
            char_end=10,
            path="Книга > Розділ",
        )
        s.add(node)
        s.flush()
        for i in range(n_spheres):
            s.add(
                Sphere(
                    run_id=run_id,
                    name=f"С{i + 1}",
                    description="Д",
                    language="uk",
                    doc_node_id=node.id,
                    book_order=i,
                )
            )
    return run_id


def test_skills_invalid_twice_fails_retryable(clean_db: Engine) -> None:
    cfg = load_config()
    run_id = _make_run(clean_db, cfg, "sha-sk-fail")
    events: list[RunProgress] = []
    tracker = ProgressTracker(clean_db, run_id, sink=events.append, min_interval=0.0)
    bad = _good(5)
    for sk in bad.skills:
        sk.sphere_refs = [1, 2]
    gen = _Gen(bad, bad)
    clients = Clients(gen=gen, dec=FakeDecision(), emb=FakeEmbedding())  # type: ignore[arg-type]
    with pytest.raises(SkillsInvalid):
        run_pipeline(
            clean_db,
            run_id,
            lambda rid: clients,
            steps=_stub_registry({"skills": run_skills}),
            stages=_DEFAULT_STAGES,
            queue=False,
            tracker=tracker,
        )
    with session_scope(clean_db) as s:
        run = s.get(PipelineRun, run_id)
        assert run is not None
        assert run.status == "failed"
        assert s.execute(select(func.count()).select_from(Skill)).scalar_one() == 0
    error = events[-1].error
    assert error is not None
    assert error.step == "skills"
    assert error.retryable is True


def test_old_config_without_skills_still_valid(clean_db: Engine) -> None:
    raw = yaml.safe_load(default_config_path().read_text(encoding="utf-8"))
    raw["steps"].pop("skills")
    cfg = RunConfig.model_validate(raw)
    assert "skills" not in cfg.steps

    run_id = _make_run(clean_db, cfg, "sha-sk-old")
    events: list[RunProgress] = []
    tracker = ProgressTracker(clean_db, run_id, sink=events.append, min_interval=0.0)
    res = run_pipeline(
        clean_db,
        run_id,
        lambda rid: make_clients(clean_db, rid, cfg, dry_run=True),
        steps=_stub_registry({"skills": run_skills}),
        stages=_DEFAULT_STAGES,
        queue=False,
        tracker=tracker,
    )
    assert res.status == "done"
    assert res.steps["skills"]["stats"] == {"skipped": True}
    assert events[-1].step_count == events[-1].steps_done == 12


def test_pipeline_dry_run_includes_skills(clean_db: Engine) -> None:
    """Конфіг за замовчуванням, фейкові клієнти: 13 кроків, навички записано."""
    cfg = load_config()
    assert list(PIPELINE_STEPS) == list(STEPS)
    run_id = _make_run(clean_db, cfg, "sha-sk-dry")
    events: list[RunProgress] = []
    tracker = ProgressTracker(clean_db, run_id, sink=events.append, min_interval=0.0)
    res = run_pipeline(
        clean_db,
        run_id,
        lambda rid: make_clients(clean_db, rid, cfg, dry_run=True),
        steps=_stub_registry({"skills": run_skills}),
        stages=_DEFAULT_STAGES,
        queue=False,
        tracker=tracker,
    )
    assert res.status == "done"
    assert events[-1].step_count == events[-1].steps_done == 13
    assert res.steps["skills"]["stats"]["skills"] == 5
    with session_scope(clean_db) as s:
        assert s.execute(select(func.count()).select_from(Skill)).scalar_one() == 5


def _narrow(n: int) -> SkillsOut:
    """Валідний набір, що спирається лише на сфери 1–3 (покриття 3/12)."""
    return SkillsOut(
        skills=[
            SkillOut(name=f"Навичка {i}", description="Опис.", sphere_refs=[1, 2, 3])
            for i in range(n)
        ]
    )


def test_skills_low_coverage_retries_with_hint(db_session: Session) -> None:
    book, run, _ = _setup(db_session, n_spheres=12)
    gen = _Gen(_narrow(5), _good(5, spheres=12))
    stats = run_skills(_ctx(db_session, book, run, gen))  # type: ignore[arg-type]
    assert stats["retries"] == 1
    assert "покривають 25% сфер" in gen.prompts[1]
    assert float(stats["spheres_covered_share"]) > 0.25  # type: ignore[arg-type]


def test_skills_low_coverage_keeps_first_when_retry_invalid(db_session: Session) -> None:
    book, run, _ = _setup(db_session, n_spheres=12)
    gen = _Gen(_narrow(5), _good(3, spheres=12))
    stats = run_skills(_ctx(db_session, book, run, gen))  # type: ignore[arg-type]
    assert stats["skills"] == 5
    assert stats["spheres_covered_share"] == 0.25


def test_skills_v1_prompt_skips_coverage_check(db_session: Session) -> None:
    book, run, _ = _setup(db_session, n_spheres=12)
    ctx = _ctx(db_session, book, run, _Gen(_narrow(5)))
    ctx.config.steps["skills"].prompt = "skills@v1"
    stats = run_skills(ctx)  # type: ignore[arg-type]
    assert stats["retries"] == 0
