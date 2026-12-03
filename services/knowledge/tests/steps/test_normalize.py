"""Тести кроку normalize: злиття дублікатів сфер, union-find, перенесення ОЗ."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from al.config import RunConfig, load_config
from al.db.models import Book, PipelineRun, Sphere, Unit, ValidationEvent
from al.llm.base import Clients
from al.llm.fakes import FakeDecision, FakeEmbedding, FakeGenerative
from al.steps.normalize import run_normalize


@dataclass
class _Ctx:
    session: Session
    run: PipelineRun
    book: Book
    config: RunConfig
    clients: Clients
    source_path: Path

    def event(self, kind: str, payload: dict) -> None:
        self.session.add(
            ValidationEvent(run_id=self.run.id, step="normalize", kind=kind, payload=payload)
        )


def _setup_spheres(
    session: Session,
    names: list[str],
    embeddings: list[list[float]],
    choice_fn,
) -> tuple[_Ctx, list[Sphere]]:
    cfg = load_config()
    book = Book(
        title="Історія",
        source_path="/tmp/n.pdf",
        source_sha256=f"norm-{uuid.uuid4().hex}",
        format="pdf",
        language="uk",
    )
    session.add(book)
    session.flush()
    run = PipelineRun(book_id=book.id, config={}, config_hash="h", status="running")
    session.add(run)
    session.flush()

    spheres: list[Sphere] = []
    for idx, (name, emb) in enumerate(zip(names, embeddings, strict=True)):
        sp = Sphere(
            run_id=run.id,
            name=name,
            description=f"Опис {name}",
            language="uk",
            book_order=idx,
            embedding=emb,
        )
        session.add(sp)
        session.flush()
        session.add(
            Unit(
                run_id=run.id,
                sphere_id=sp.id,
                type="fact",
                text=f"Факт про {name}",
                language="uk",
                quote=f"Цитата про {name}",
            )
        )
        spheres.append(sp)
    session.flush()

    fake_dec = FakeDecision(choice_rule=choice_fn)

    class _DecWrap:
        def __init__(self, inner):
            self.inner = inner

        def choice(self, context, question, options, *, model, meta, allow_none=True):
            return self.inner.choice(
                context, question, options, model=model, meta=meta, allow_none=allow_none
            ).value

        def yes_no(self, *a, **kw):
            raise NotImplementedError

        def score(self, *a, **kw):
            raise NotImplementedError

    ctx = _Ctx(
        session=session,
        run=run,
        book=book,
        config=cfg,
        clients=Clients(gen=FakeGenerative(), dec=_DecWrap(fake_dec), emb=FakeEmbedding()),  # type: ignore[arg-type]
        source_path=Path("/tmp/n.pdf"),
    )
    ctx._fake_dec = fake_dec  # type: ignore[attr-defined]
    return ctx, spheres


def _unit_vec(idx: int) -> list[float]:
    v = [0.0] * 1536
    v[idx] = 1.0
    return v


def test_normalize_merges_when_p_high_and_moves_units(db_session: Session) -> None:
    same_emb = _unit_vec(0)
    ctx, spheres = _setup_spheres(
        db_session,
        ["Хмельниччина", "Національно-визвольна війна 1648 року"],
        [same_emb, same_emb],
        lambda _c, _q, opts: (0, [0.9] * len(opts)),
    )
    stats = run_normalize(ctx)  # type: ignore[arg-type]
    db_session.flush()

    assert stats["merged"] == 1
    s0, s1 = spheres
    db_session.refresh(s0)
    db_session.refresh(s1)
    assert s0.merged_into is None
    assert s1.merged_into == s0.id
    assert s1.status == "rejected"
    assert s1.status_reason == "merged"

    units = db_session.execute(select(Unit).where(Unit.run_id == ctx.run.id)).scalars().all()
    assert all(u.sphere_id == s0.id for u in units)


def test_normalize_no_merge_when_p_low(db_session: Session) -> None:
    same_emb = _unit_vec(0)
    ctx, spheres = _setup_spheres(
        db_session,
        ["А", "Б"],
        [same_emb, same_emb],
        lambda _c, _q, opts: (0, [0.4] * len(opts)),
    )
    stats = run_normalize(ctx)  # type: ignore[arg-type]
    db_session.flush()

    assert stats["merged"] == 0
    for s in spheres:
        db_session.refresh(s)
        assert s.merged_into is None


def test_normalize_transitive_chain_merges_into_a(db_session: Session) -> None:
    same_emb = _unit_vec(0)

    def _pair_rule(_ctx: str, q: str, opts: list[str]) -> tuple[int | None, list[float]]:
        if "«A»" in q and "B" in opts:
            idx = opts.index("B")
            probs = [0.05] * len(opts)
            probs[idx] = 0.9
            return idx, probs
        if "«B»" in q and "C" in opts:
            idx = opts.index("C")
            probs = [0.05] * len(opts)
            probs[idx] = 0.9
            return idx, probs
        return None, [0.1] * len(opts)

    ctx, spheres = _setup_spheres(
        db_session,
        ["A", "B", "C"],
        [same_emb, same_emb, same_emb],
        _pair_rule,
    )
    stats = run_normalize(ctx)  # type: ignore[arg-type]
    db_session.flush()

    assert stats["merged"] == 2
    a, b, c = spheres
    db_session.refresh(a)
    db_session.refresh(b)
    db_session.refresh(c)
    assert a.merged_into is None
    assert b.merged_into == a.id
    assert c.merged_into == a.id


def test_normalize_no_candidates_skips_decision_calls(db_session: Session) -> None:
    ctx, _spheres = _setup_spheres(
        db_session,
        ["Сфера 1", "Сфера 2"],
        [_unit_vec(0), _unit_vec(1)],
        lambda _c, _q, opts: (0, [0.9] * len(opts)),
    )
    stats = run_normalize(ctx)  # type: ignore[arg-type]
    assert stats["checked"] == 0
    assert len(ctx._fake_dec.calls) == 0  # type: ignore[attr-defined]


def test_normalize_parallel_matches_sequential(db_session: Session) -> None:
    same_emb = _unit_vec(0)

    def _rule(_ctx: str, q: str, opts: list[str]) -> tuple[int | None, list[float]]:
        if "«A»" in q and "B" in opts:
            probs = [0.05] * len(opts)
            probs[opts.index("B")] = 0.9
            return opts.index("B"), probs
        if "«B»" in q and "C" in opts:
            probs = [0.05] * len(opts)
            probs[opts.index("C")] = 0.9
            return opts.index("C"), probs
        return None, [0.1] * len(opts)

    def _run(concurrency: int) -> tuple[dict[str, object], dict[str, str | None]]:
        ctx, spheres = _setup_spheres(
            db_session,
            ["A", "B", "C", "D"],
            [same_emb, same_emb, same_emb, _unit_vec(1)],
            _rule,
        )
        ctx.config.concurrency = concurrency
        stats = run_normalize(ctx)  # type: ignore[arg-type]
        db_session.flush()
        id_to_name = {s.id: s.name for s in spheres}
        merged_map = {
            s.name: (id_to_name[s.merged_into] if s.merged_into else None) for s in spheres
        }
        return stats, merged_map

    seq_stats, seq_map = _run(1)
    par_stats, par_map = _run(8)
    assert seq_stats["merged"] == 2
    assert par_stats == seq_stats
    assert par_map == seq_map


def test_normalize_merges_same_names_without_llm_and_dedupes_options(
    db_session: Session,
) -> None:
    same_emb = _unit_vec(0)
    seen_opts: list[list[str]] = []

    def _rule(_c: str, _q: str, opts: list[str]) -> tuple[int | None, list[float]]:
        seen_opts.append(list(opts))
        return None, [0.1] * len(opts)

    ctx, spheres = _setup_spheres(
        db_session,
        [
            "Динамическое программирование",
            "динамическое  программирование",
            "Динамическое программирование.",
            "Рюкзак",
        ],
        [same_emb, same_emb, same_emb, same_emb],
        _rule,
    )
    stats = run_normalize(ctx)  # type: ignore[arg-type]
    db_session.flush()

    assert stats["same_name"] == 2
    assert stats["merged"] == 2
    dp0, dp1, dp2, knap = spheres
    for s in spheres:
        db_session.refresh(s)
    assert dp0.merged_into is None and knap.merged_into is None
    assert dp1.merged_into == dp0.id and dp2.merged_into == dp0.id
    # Варіанти choice без повторів: група однакових назв — один варіант.
    assert seen_opts
    assert all(len(o) == len(set(o)) for o in seen_opts)
