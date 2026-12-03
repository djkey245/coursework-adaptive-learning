"""Тести кроку edges: кандидати, верифікація, encompasses, невідомі ID, заборона петель."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from al.config import RunConfig, load_config
from al.db.models import Book, DocNode, PipelineRun, Sphere, SphereEdge, ValidationEvent
from al.llm.base import Clients, ProbSource, Score, YesNo
from al.llm.fakes import FakeEmbedding, FakeGenerative
from al.steps.edges import (
    VERIFY_RULES,
    EdgeCandidateItem,
    EdgeCandidatesOut,
    run_edges,
    verify_context,
)


@dataclass
class _Ctx:
    session: Session
    run: PipelineRun
    book: Book
    config: RunConfig
    clients: Clients
    source_path: Path

    def progress_counter(self, total: int):
        return lambda: None

    def event(self, kind: str, payload: dict) -> None:
        self.session.add(
            ValidationEvent(run_id=self.run.id, step="edges", kind=kind, payload=payload)
        )


def _vec(idx: int) -> list[float]:
    v = [0.0] * 1536
    v[idx] = 1.0
    return v


def test_edges_candidates_verify_encompasses_and_unknown_id(db_session: Session) -> None:
    cfg = load_config()
    cfg.steps["edges"].params["p_threshold"] = 0.6
    cfg.steps["edges"].params["candidate_generator"] = True
    cfg.steps["edges"].params["candidate_batch_size"] = 1
    cfg.steps["edges"].params["k_prev_in_chapter"] = 1
    cfg.steps["edges"].params["k_embed"] = 0

    book = Book(
        title="Історія",
        source_path="/tmp/e.pdf",
        source_sha256=f"edges-{uuid.uuid4().hex}",
        format="pdf",
        language="uk",
    )
    db_session.add(book)
    db_session.flush()
    run = PipelineRun(book_id=book.id, config={}, config_hash="h", status="running")
    db_session.add(run)
    db_session.flush()
    chap = DocNode(
        run_id=run.id,
        level=1,
        ordinal=0,
        title="Розділ 1",
        page_start=1,
        page_end=1,
        char_start=0,
        char_end=100,
        path="Історія > Розділ 1",
    )
    db_session.add(chap)
    db_session.flush()

    sa = Sphere(
        run_id=run.id,
        name="A",
        description="База",
        language="uk",
        doc_node_id=chap.id,
        book_order=0,
        embedding=_vec(0),
    )
    sb = Sphere(
        run_id=run.id,
        name="B",
        description="Середня",
        language="uk",
        doc_node_id=chap.id,
        book_order=1,
        embedding=_vec(1),
    )
    sc = Sphere(
        run_id=run.id,
        name="C",
        description="Просунута",
        language="uk",
        doc_node_id=chap.id,
        book_order=2,
        embedding=_vec(2),
    )
    db_session.add_all([sa, sb, sc])
    db_session.flush()

    unknown_uuid = str(uuid.uuid4())

    def _gen_handler(prompt: str) -> EdgeCandidatesOut:
        if f"ID: {sc.id}" in prompt:
            # Для C пропонуємо A, саму C (має ігноруватись) і невідомий ID
            return EdgeCandidatesOut(
                items=[
                    EdgeCandidateItem(sphere_id=str(sa.id), reason="основа"),
                    EdgeCandidateItem(sphere_id=str(sc.id), reason="петля"),
                    EdgeCandidateItem(sphere_id=unknown_uuid, reason="вигадка"),
                ]
            )
        return EdgeCandidatesOut(items=[])

    fake_gen = FakeGenerative({"edge_candidate_generator": _gen_handler})

    class _GenWrap:
        def generate(self, prompt, schema, *, model, meta, thinking=None):
            return fake_gen.generate(prompt, schema, model=model, meta=meta).value

        def generate_batch(
            self, prompts, schema, *, model, meta, thinking=None, job_name=None, wait=True
        ):
            return [self.generate(p, schema, model=model, meta=meta) for p in prompts]

    class _DecWrap:
        calls: list[list[str]] = []

        def yes_no(self, context, questions, *, model, meta):
            self.calls.append(list(questions))
            res = []
            for q in questions:
                if "тренує" in q:
                    res.append(YesNo(p_yes=0.75, source=ProbSource.native))
                elif "«A»" in q and "«C»" in q:
                    res.append(YesNo(p_yes=0.8, source=ProbSource.native))
                elif "«B»" in q and "«C»" in q:
                    res.append(YesNo(p_yes=0.3, source=ProbSource.native))
                else:
                    res.append(YesNo(p_yes=0.2, source=ProbSource.native))
            return res

    dec = _DecWrap()
    ctx = _Ctx(
        session=db_session,
        run=run,
        book=book,
        config=cfg,
        clients=Clients(gen=_GenWrap(), dec=dec, emb=FakeEmbedding()),  # type: ignore[arg-type]
        source_path=Path("/tmp/e.pdf"),
    )
    edge_stats = run_edges(ctx)  # type: ignore[arg-type]
    db_session.flush()
    # Ваги encompasses — у тому ж запиті, що й перевірка: по питанню на кандидата.
    assert dec.calls
    for qs in dec.calls:
        enc = [q for q in qs if "тренує" in q]
        assert len(enc) * 2 == len(qs)
    assert edge_stats["encompasses"] == 1

    prereqs = (
        db_session.execute(
            select(SphereEdge).where(SphereEdge.run_id == run.id, SphereEdge.type == "prerequisite")
        )
        .scalars()
        .all()
    )
    assert all(e.src_id != e.dst_id for e in prereqs)

    edge_ac = next(e for e in prereqs if e.src_id == sa.id and e.dst_id == sc.id)
    assert edge_ac.status == "proposed"
    assert "llm" in edge_ac.candidate_source

    edge_bc = next(e for e in prereqs if e.src_id == sb.id and e.dst_id == sc.id)
    assert edge_bc.status == "rejected"
    assert edge_bc.status_reason == "below_threshold"
    assert "prev_in_chapter" in edge_bc.candidate_source

    encs = (
        db_session.execute(
            select(SphereEdge).where(SphereEdge.run_id == run.id, SphereEdge.type == "encompasses")
        )
        .scalars()
        .all()
    )
    assert len(encs) == 1
    assert encs[0].src_id == sc.id
    assert encs[0].dst_id == sa.id
    assert encs[0].weight == 0.75

    events = (
        db_session.execute(select(ValidationEvent).where(ValidationEvent.run_id == run.id))
        .scalars()
        .all()
    )
    assert any(e.kind == "unknown_candidate" for e in events)


def _graded_vec(i: int) -> list[float]:
    """Вектори, де схожість спадає з відстанню за індексом."""
    import math

    v = [0.0] * 1536
    angle = i * 0.02
    v[0] = math.cos(angle)
    v[1] = math.sin(angle)
    return v


def _setup_many_spheres(db_session: Session, n: int) -> tuple[PipelineRun, Book, list[Sphere]]:
    book = Book(
        title="Велика книга",
        source_path="/tmp/big.pdf",
        source_sha256=f"edges-big-{uuid.uuid4().hex}",
        format="pdf",
        language="uk",
    )
    db_session.add(book)
    db_session.flush()
    run = PipelineRun(book_id=book.id, config={}, config_hash="h", status="running")
    db_session.add(run)
    db_session.flush()
    chap = DocNode(
        run_id=run.id,
        level=1,
        ordinal=0,
        title="Розділ",
        page_start=1,
        page_end=1,
        char_start=0,
        char_end=100,
        path="Книга > Розділ",
    )
    db_session.add(chap)
    db_session.flush()
    spheres = [
        Sphere(
            run_id=run.id,
            name=f"S{i}",
            description=f"Опис {i}",
            language="uk",
            doc_node_id=chap.id,
            book_order=i,
            embedding=_graded_vec(i),
        )
        for i in range(n)
    ]
    db_session.add_all(spheres)
    db_session.flush()
    return run, book, spheres


def test_edges_catalog_is_bounded_and_outside_ids_rejected(db_session: Session) -> None:
    cfg = load_config()
    cfg.steps["edges"].params.update(
        {
            "catalog_k": 5,
            "k_prev_in_chapter": 2,
            "k_embed": 0,
            "candidate_generator": True,
            "candidate_batch_size": 1,
        }
    )
    run, book, spheres = _setup_many_spheres(db_session, 30)
    target, far = spheres[20], spheres[0]

    catalog_sizes: list[int] = []

    def _gen_handler(prompt: str) -> EdgeCandidatesOut:
        catalog_sizes.append(
            sum(1 for line in prompt.splitlines() if line.startswith("- ") and " | " in line)
        )
        if f"ID: {target.id}" in prompt:
            # S0 далеко від S20 за ембедингом і не попередня в розділі -> поза каталогом
            return EdgeCandidatesOut(items=[EdgeCandidateItem(sphere_id=str(far.id))])
        return EdgeCandidatesOut(items=[])

    fake_gen = FakeGenerative({"edge_candidate_generator": _gen_handler})

    class _GenWrap:
        def generate(self, prompt, schema, *, model, meta, thinking=None):
            return fake_gen.generate(prompt, schema, model=model, meta=meta).value

        def generate_batch(
            self, prompts, schema, *, model, meta, thinking=None, job_name=None, wait=True
        ):
            return [self.generate(p, schema, model=model, meta=meta) for p in prompts]

    class _DecWrap:
        def yes_no(self, context, questions, *, model, meta):
            return [YesNo(p_yes=0.9, source=ProbSource.native) for _ in questions]

        def score(self, context, questions, *, model, meta):
            return [Score(value=0.5, source=ProbSource.native) for _ in questions]

    ctx = _Ctx(
        session=db_session,
        run=run,
        book=book,
        config=cfg,
        clients=Clients(gen=_GenWrap(), dec=_DecWrap(), emb=FakeEmbedding()),  # type: ignore[arg-type]
        source_path=Path("/tmp/big.pdf"),
    )
    run_edges(ctx)  # type: ignore[arg-type]
    db_session.flush()

    assert len(catalog_sizes) == 30
    assert max(catalog_sizes) <= 5 + 2  # catalog_k + попередні в розділі, а не всі 30

    prereqs = (
        db_session.execute(
            select(SphereEdge).where(SphereEdge.run_id == run.id, SphereEdge.type == "prerequisite")
        )
        .scalars()
        .all()
    )
    assert not any(e.src_id == far.id and e.dst_id == target.id for e in prereqs)
    events = (
        db_session.execute(
            select(ValidationEvent).where(
                ValidationEvent.run_id == run.id, ValidationEvent.kind == "unknown_candidate"
            )
        )
        .scalars()
        .all()
    )
    assert any(ev.payload["candidate_id"] == str(far.id) for ev in events)


def test_edges_parallel_matches_sequential(db_session: Session) -> None:
    def _run(concurrency: int) -> set[tuple[str, str, str, float]]:
        cfg = load_config()
        cfg.concurrency = concurrency
        cfg.steps["edges"].params.update(
            {
                "catalog_k": 6,
                "k_prev_in_chapter": 2,
                "k_embed": 2,
                "candidate_generator": True,
                "candidate_batch_size": 1,
            }
        )
        run, book, spheres = _setup_many_spheres(db_session, 25)
        name_of = {s.id: s.name for s in spheres}

        def _gen_handler(prompt: str) -> EdgeCandidatesOut:
            ids = [
                line[2:].split(" | ")[0]
                for line in prompt.splitlines()
                if line.startswith("- ") and " | " in line
            ]
            return EdgeCandidatesOut(items=[EdgeCandidateItem(sphere_id=i) for i in ids[:2]])

        fake_gen = FakeGenerative({"edge_candidate_generator": _gen_handler})

        class _GenWrap:
            def generate(self, prompt, schema, *, model, meta, thinking=None):
                return fake_gen.generate(prompt, schema, model=model, meta=meta).value

            def generate_batch(
                self, prompts, schema, *, model, meta, thinking=None, job_name=None, wait=True
            ):
                return [self.generate(p, schema, model=model, meta=meta) for p in prompts]

        class _DecWrap:
            def yes_no(self, context, questions, *, model, meta):
                return [
                    YesNo(p_yes=0.9 if len(q) % 2 else 0.2, source=ProbSource.native)
                    for q in questions
                ]

            def score(self, context, questions, *, model, meta):
                return [Score(value=0.4, source=ProbSource.native) for _ in questions]

        ctx = _Ctx(
            session=db_session,
            run=run,
            book=book,
            config=cfg,
            clients=Clients(gen=_GenWrap(), dec=_DecWrap(), emb=FakeEmbedding()),  # type: ignore[arg-type]
            source_path=Path("/tmp/big.pdf"),
        )
        run_edges(ctx)  # type: ignore[arg-type]
        db_session.flush()
        edges = (
            db_session.execute(select(SphereEdge).where(SphereEdge.run_id == run.id))
            .scalars()
            .all()
        )
        return {(e.type, name_of[e.src_id], name_of[e.dst_id], round(e.p or 0, 3)) for e in edges}

    sequential = _run(1)
    assert sequential
    assert _run(8) == sequential


def test_edges_without_generator_makes_no_generate_calls(db_session: Session) -> None:
    cfg = load_config()
    cfg.steps["edges"].params.update(
        {"candidate_generator": False, "k_prev_in_chapter": 2, "k_embed": 3}
    )
    run, book, spheres = _setup_many_spheres(db_session, 10)

    class _GenFail:
        def generate(self, *args, **kwargs):
            raise AssertionError("генератор не має викликатися")

        def generate_batch(self, *args, **kwargs):
            raise AssertionError("генератор не має викликатися")

    class _DecWrap:
        def yes_no(self, context, questions, *, model, meta):
            return [YesNo(p_yes=0.9, source=ProbSource.native) for _ in questions]

        def score(self, context, questions, *, model, meta):
            return [Score(value=0.5, source=ProbSource.native) for _ in questions]

    ctx = _Ctx(
        session=db_session,
        run=run,
        book=book,
        config=cfg,
        clients=Clients(gen=_GenFail(), dec=_DecWrap(), emb=FakeEmbedding()),  # type: ignore[arg-type]
        source_path=Path("/tmp/big.pdf"),
    )
    stats = run_edges(ctx)  # type: ignore[arg-type]
    db_session.flush()
    assert stats["candidate_generator"] is False
    edges = (
        db_session.execute(
            select(SphereEdge).where(SphereEdge.run_id == run.id, SphereEdge.type == "prerequisite")
        )
        .scalars()
        .all()
    )
    assert edges
    assert all("llm" not in e.candidate_source for e in edges)


def test_edges_batched_candidates_and_batch_mode(db_session: Session) -> None:
    from al.steps.edges import BatchedEdgeCandidatesOut, TargetCandidates

    cfg = load_config()
    cfg.steps["edges"].mode = "batch"
    cfg.steps["edges"].params.update(
        {
            "candidate_generator": True,
            "candidate_batch_size": 3,
            "k_prev_in_chapter": 1,
            "k_embed": 0,
            "p_threshold": 0.6,
        }
    )
    run, book, spheres = _setup_many_spheres(db_session, 6)
    batch_prompts_seen: list[str] = []

    class _BatchGenWrap:
        def generate_batch(
            self, prompts, schema, *, model, meta, thinking=None, job_name=None, wait=True
        ):
            assert schema is BatchedEdgeCandidatesOut
            batch_prompts_seen.extend(prompts)
            return [
                BatchedEdgeCandidatesOut(
                    targets=[
                        TargetCandidates(
                            target_id=str(spheres[2].id),
                            items=[EdgeCandidateItem(sphere_id=str(spheres[0].id))],
                        )
                    ]
                )
                for _ in prompts
            ]

    class _DecWrap:
        def yes_no(self, context, questions, *, model, meta):
            return [YesNo(p_yes=0.9, source=ProbSource.native) for _ in questions]

        def score(self, context, questions, *, model, meta):
            return [Score(value=0.6, source=ProbSource.native) for _ in questions]

    ctx = _Ctx(
        session=db_session,
        run=run,
        book=book,
        config=cfg,
        clients=Clients(gen=_BatchGenWrap(), dec=_DecWrap(), emb=FakeEmbedding()),  # type: ignore[arg-type]
        source_path=Path("/tmp/big.pdf"),
    )
    run_edges(ctx)  # type: ignore[arg-type]
    db_session.flush()
    assert len(batch_prompts_seen) == 2
    edges = (
        db_session.execute(
            select(SphereEdge).where(
                SphereEdge.run_id == run.id,
                SphereEdge.src_id == spheres[0].id,
                SphereEdge.dst_id == spheres[2].id,
                SphereEdge.type == "prerequisite",
            )
        )
        .scalars()
        .all()
    )
    assert len(edges) == 1
    assert "llm" in edges[0].candidate_source


def test_verify_context_states_what_is_not_a_prerequisite() -> None:
    b = Sphere(id=uuid.uuid4(), name="Б", description="d")
    a = Sphere(id=uuid.uuid4(), name="А", description="d")
    ctx = verify_context(b, [a], {})
    assert ctx.startswith(VERIFY_RULES)
    assert "раніше в часі" in ctx and "частина — ціле" in ctx
    assert "«А»" in ctx and "«Б»" in ctx
