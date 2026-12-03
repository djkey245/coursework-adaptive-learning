"""Тести кроку entities: злиття сутностей ОЗ і `precedes` за датами (ADR-0010)."""

from __future__ import annotations

import dataclasses
import re
import uuid
from dataclasses import dataclass
from pathlib import Path

import pytest
import yaml
from sqlalchemy import func, select
from sqlalchemy.orm import Session

import al.steps.entities as entities_step
from al.config import RunConfig, StepConfig, default_config_path, load_config
from al.db.models import (
    Book,
    BookEntity,
    Chunk,
    DocNode,
    PipelineRun,
    Sphere,
    Unit,
    UnitEntity,
    UnitLink,
    ValidationEvent,
)
from al.llm.base import BatchPendingError, Clients, ProbSource, RawClients, YesNo
from al.llm.fakes import FakeDecision, FakeEmbedding, FakeGenerative
from al.relations.entities import Mention, MentionsOut, UnitMentions
from al.steps.entities import run_entities


class _Dec:
    """Фейкова decision-модель: однакова ймовірність «так» для кожного питання."""

    def __init__(self, p_yes: float = 0.9) -> None:
        self.p_yes = p_yes
        self.questions: list[str] = []
        self.models: list[str] = []

    def yes_no(self, context, questions, *, model, meta):
        self.questions.extend(questions)
        self.models.append(model)
        return [YesNo(p_yes=self.p_yes, source=ProbSource.native) for _ in questions]


class _Emb:
    """Фейкові ембединги: ортогональні вектори, тож сусідів за косинусом немає."""

    def __init__(self) -> None:
        self.calls = 0
        self.texts: list[str] = []

    def embed(self, texts, *, task, model, meta, dim=1536):
        self.calls += 1
        self.texts.extend(texts)
        out = []
        for i, _t in enumerate(texts):
            v = [0.0] * 8
            v[i % 8] = 1.0
            out.append(v)
        return out


_LINE = re.compile(r"^(\d+)\. (.*?) — ", re.M)


class _Gen(FakeGenerative):
    """Фейковий витяг: згадки за текстом ОЗ (`spec`: текст → [(назва, kind)]), поверхня = назва."""

    def __init__(self, spec: dict[str, list[tuple[str, str]]]) -> None:
        super().__init__(
            {"entity_extractor": lambda prompt: self._respond(prompt)}  # type: ignore[arg-type]
        )
        self.spec = spec
        self.metas: list[tuple[str, str, str]] = []
        self.models: list[str] = []
        self.thinkings: list[object] = []
        self.batch_jobs: list[object] = []
        self.batch_error: Exception | None = None

    def _respond(self, prompt: str) -> MentionsOut:
        units = [
            UnitMentions(
                unit=int(n),
                mentions=[
                    Mention(surface=name, name=name, kind=kind)  # type: ignore[arg-type]
                    for name, kind in self.spec.get(text, [])
                ],
            )
            for n, text in _LINE.findall(prompt)
        ]
        return MentionsOut(units=units)

    def generate(self, prompt, schema, *, model, meta, thinking=None):  # type: ignore[no-untyped-def]
        self.metas.append((meta.step, meta.role, meta.prompt))  # type: ignore[arg-type]
        self.models.append(model)
        self.thinkings.append(thinking)
        # Контракт `Clients`: повертається сама схема, а не `RawResult` сирого клієнта.
        return super().generate(prompt, schema, model=model, meta=meta, thinking=thinking).value

    def generate_batch(
        self, prompts, schema, *, model, meta, thinking=None, job_name=None, wait=True
    ):  # type: ignore[no-untyped-def]
        self.batch_jobs.append(job_name)
        if self.batch_error is not None:
            raise self.batch_error
        # Базовий `generate_batch` викликає перевизначений `generate`, тож тут уже схеми.
        return super().generate_batch(
            prompts, schema, model=model, meta=meta, thinking=thinking, job_name=job_name, wait=wait
        )


@dataclass
class _Ctx:
    session: Session
    run: PipelineRun
    book: Book
    config: RunConfig
    clients: Clients
    source_path: Path = Path("/tmp/ent.pdf")
    pending_batch_job: str | None = None

    def progress_counter(self, total: int):
        return lambda: None

    def event(self, kind: str, payload: dict) -> None:
        self.session.add(
            ValidationEvent(run_id=self.run.id, step="entities", kind=kind, payload=payload)
        )


def _cfg(**params: object) -> RunConfig:
    cfg = load_config()
    cfg.steps["entities"] = StepConfig(  # type: ignore[index]
        model="gemini-3.1-flash-lite",
        thinking="minimal",
        prompt="entities@v2",
        params={"max_share": 1.0, "merge_model": "gemini-decision-1", **params},
    )
    return cfg


def _setup(
    db: Session, units_spec: list[tuple[str, str, list[tuple[str, str]]]]
) -> tuple[Book, PipelineRun, list[Unit]]:
    """`units_spec`: (текст ОЗ, статус, [(назва, kind)]) — по одному чанку на ОЗ.

    Згадки не пишуться в БД: їх віддає fake-генератор (`db.info["spec"]`) у відповідь
    на виклик кроку.
    """
    book = Book(
        title="Історія",
        source_path="/tmp/ent.pdf",
        source_sha256=f"ent-{uuid.uuid4().hex}",
        format="pdf",
        language="uk",
    )
    db.add(book)
    db.flush()
    run = PipelineRun(book_id=book.id, config={}, config_hash="h", status="running")
    db.add(run)
    db.flush()
    node = DocNode(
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
    db.add(node)
    db.flush()
    sphere = Sphere(
        run_id=run.id, name="С", description="Д", language="uk", doc_node_id=node.id, book_order=0
    )
    db.add(sphere)
    db.flush()
    units: list[Unit] = []
    spec: dict[str, list[tuple[str, str]]] = {}
    for i, (text, status, mentions) in enumerate(units_spec):
        ch = Chunk(
            run_id=run.id,
            doc_node_id=node.id,
            ordinal=i,
            text=text,
            prefix=node.path,
            page_start=1,
            page_end=1,
        )
        db.add(ch)
        db.flush()
        u = Unit(
            run_id=run.id,
            sphere_id=sphere.id,
            type="fact",
            text=text,
            language="uk",
            quote=text,
            evidence_chunk_ids=[ch.id],
            status=status,
        )
        db.add(u)
        db.flush()
        spec[text] = mentions
        units.append(u)
    db.flush()
    db.info["spec"] = spec
    return book, run, units


def _ctx(
    db: Session, book: Book, run: PipelineRun, cfg: RunConfig, dec=None, emb=None, gen=None
) -> _Ctx:
    gen = gen or _Gen(db.info["spec"])
    clients = Clients(gen=gen, dec=dec or _Dec(), emb=emb or _Emb())  # type: ignore[arg-type]
    return _Ctx(session=db, run=run, book=book, config=cfg, clients=clients)


def _count(db: Session, model, run_id: uuid.UUID) -> int:
    return db.execute(
        select(func.count()).select_from(model).where(model.run_id == run_id)
    ).scalar_one()


def test_entities_step_builds_entities_and_precedes(db_session: Session) -> None:
    book, run, units = _setup(
        db_session,
        [
            (
                "У 1654 р. Хмельницький уклав угоду в Переяславі.",
                "proposed",
                [("Хмельницький", "person")],
            ),
            (
                "У 1648 р. Богдан Хмельницький підняв повстання.",
                "proposed",
                [("Богдан Хмельницький", "person")],
            ),
        ],
    )
    dec = _Dec()
    emb = _Emb()
    ctx = _ctx(db_session, book, run, _cfg(), dec=dec, emb=emb)
    stats = run_entities(ctx)  # type: ignore[arg-type]
    db_session.flush()

    ents = db_session.execute(select(BookEntity).where(BookEntity.run_id == run.id)).scalars().all()
    assert len(ents) == 1
    assert ents[0].n_units == 2
    assert ents[0].kind == "person"
    # Злита особа отримує повне ім'я (більше слів), а не коротку форму.
    assert ents[0].name == "Богдан Хмельницький"
    # Особи не йдуть на decision.
    assert dec.questions == []
    # Назви осіб не ембедяться: їхні пари не йдуть на decision.
    assert emb.calls == 0

    links = db_session.execute(select(UnitLink).where(UnitLink.run_id == run.id)).scalars().all()
    assert len(links) == 1
    link = links[0]
    assert (link.src_unit_id, link.dst_unit_id) == (units[1].id, units[0].id)
    assert link.type == "precedes"
    assert link.source == "dates"
    assert link.evidence == {"dates": [[1648, 0, 0], [1654, 0, 0]], "entity_ids": [str(ents[0].id)]}

    ue = db_session.execute(select(UnitEntity).where(UnitEntity.run_id == run.id)).scalars().all()
    assert {m.entity_id for m in ue} == {ents[0].id}

    assert stats["entities"] == 1
    assert stats["mentions"] == 2
    assert stats["merged_persons"] == 1
    assert stats["merged_by_decision"] == 0
    assert stats["precedes"] == 1


def test_entities_step_skips_rejected_units(db_session: Session) -> None:
    book, run, units = _setup(
        db_session,
        [
            ("У 1648 р. Хмельницький підняв повстання.", "proposed", [("Хмельницький", "person")]),
            ("У 1654 р. Хмельницький уклав угоду.", "proposed", [("Хмельницький", "person")]),
            ("У 1660 р. Хмельницький помер.", "rejected", [("Хмельницький", "person")]),
        ],
    )
    run_entities(_ctx(db_session, book, run, _cfg()))  # type: ignore[arg-type]
    db_session.flush()

    ents = db_session.execute(select(BookEntity).where(BookEntity.run_id == run.id)).scalars().all()
    assert len(ents) == 1
    assert ents[0].n_units == 2
    links = db_session.execute(select(UnitLink).where(UnitLink.run_id == run.id)).scalars().all()
    assert [(lk.src_unit_id, lk.dst_unit_id) for lk in links] == [(units[0].id, units[1].id)]
    # Відхилена ОЗ не потрапляє у вікна, тож згадок для неї немає взагалі.
    assert (
        db_session.execute(
            select(func.count()).select_from(UnitEntity).where(UnitEntity.unit_id == units[2].id)
        ).scalar_one()
        == 0
    )


def test_entities_step_generic_no_links(db_session: Session) -> None:
    book, run, _units = _setup(
        db_session,
        [
            ("У 1648 р. в Україні почалося повстання.", "proposed", [("Україна", "place")]),
            ("У 1654 р. Україна уклала угоду.", "proposed", [("Україна", "place")]),
            ("У 1660 р. сталася подія.", "proposed", []),
        ],
    )
    cfg = _cfg()
    cfg.steps["entities"].params.pop("max_share")  # type: ignore[index]
    stats = run_entities(_ctx(db_session, book, run, cfg))  # type: ignore[arg-type]
    db_session.flush()

    ents = db_session.execute(select(BookEntity).where(BookEntity.run_id == run.id)).scalars().all()
    assert len(ents) == 1
    assert ents[0].generic is True
    assert _count(db_session, UnitLink, run.id) == 0
    assert stats["generic"] == 1
    assert stats["precedes"] == 0


def test_entities_step_idempotent(db_session: Session) -> None:
    book, run, _units = _setup(
        db_session,
        [
            (
                "У 1648 р. Січ обрала гетьмана.",
                "proposed",
                [("Січ", "org"), ("Гетьман", "concept")],
            ),
            ("У 1654 р. Січ підтримала угоду.", "proposed", [("Січ", "place")]),
        ],
    )
    cfg = _cfg()
    first = run_entities(_ctx(db_session, book, run, cfg))  # type: ignore[arg-type]
    db_session.flush()
    counts = (
        _count(db_session, BookEntity, run.id),
        _count(db_session, UnitLink, run.id),
        _count(db_session, UnitEntity, run.id),
    )
    second = run_entities(_ctx(db_session, book, run, cfg))  # type: ignore[arg-type]
    db_session.flush()
    assert (
        _count(db_session, BookEntity, run.id),
        _count(db_session, UnitLink, run.id),
        _count(db_session, UnitEntity, run.id),
    ) == counts
    assert counts == (2, 1, 3)
    assert first == second
    ue = db_session.execute(select(UnitEntity).where(UnitEntity.run_id == run.id)).scalars().all()
    assert all(m.entity_id is not None for m in ue)


def test_entities_step_skipped_without_config(db_session: Session) -> None:
    raw = yaml.safe_load(default_config_path().read_text(encoding="utf-8"))
    raw["steps"].pop("entities", None)
    # Старий конфіг: без розділу entities і без згадок у extract (extract@v8).
    raw["steps"]["extract"]["params"].pop("entities", None)
    raw["steps"]["extract"]["prompt"] = "extract@v8"
    cfg = RunConfig.model_validate(raw)
    assert "entities" not in cfg.steps

    book, run, _units = _setup(
        db_session,
        [("У 1648 р. Хмельницький.", "proposed", [("Хмельницький", "person")])],
    )
    emb = _Emb()
    assert run_entities(_ctx(db_session, book, run, cfg, emb=emb)) == {"skipped": True}  # type: ignore[arg-type]
    assert run_entities(_ctx(db_session, book, run, _cfg(enabled=False), emb=emb)) == {  # type: ignore[arg-type]
        "skipped": True
    }
    assert emb.calls == 0
    assert _count(db_session, BookEntity, run.id) == 0


def test_entities_step_decision_merge(db_session: Session) -> None:
    book, run, _units = _setup(
        db_session,
        [
            ("Запорозька Січ мала раду.", "proposed", [("Січ", "org")]),
            ("Січ стояла на Дніпрі.", "proposed", [("Січ", "place")]),
        ],
    )
    dec = _Dec(0.9)
    emb = _Emb()
    stats = run_entities(_ctx(db_session, book, run, _cfg(), dec=dec, emb=emb))  # type: ignore[arg-type]
    db_session.flush()

    ents = db_session.execute(select(BookEntity).where(BookEntity.run_id == run.id)).scalars().all()
    assert len(ents) == 1
    assert ents[0].kinds == {"org": 1, "place": 1}
    assert ents[0].n_units == 2
    assert len(dec.questions) == 1
    assert emb.calls == 1
    assert stats["merge_candidates"] == 1
    assert stats["merged_by_decision"] == 1


def test_entities_step_decision_rejects_below_threshold(db_session: Session) -> None:
    book, run, _units = _setup(
        db_session,
        [
            ("Запорозька Січ мала раду.", "proposed", [("Січ", "org")]),
            ("Січ стояла на Дніпрі.", "proposed", [("Січ", "place")]),
        ],
    )
    stats = run_entities(_ctx(db_session, book, run, _cfg(), dec=_Dec(0.5)))  # type: ignore[arg-type]
    db_session.flush()
    assert _count(db_session, BookEntity, run.id) == 2
    assert stats["merged_by_decision"] == 0


def test_entities_step_embeds_only_non_persons(db_session: Session) -> None:
    book, run, _units = _setup(
        db_session,
        [
            (
                "Хмельницький очолив Військо Запорозьке.",
                "proposed",
                [
                    ("Хмельницький", "person"),
                    ("Військо Запорозьке", "org"),
                ],
            ),
            ("Січ стояла на Дніпро.", "proposed", [("Січ", "place"), ("Дніпро", "place")]),
        ],
    )
    emb = _Emb()
    run_entities(_ctx(db_session, book, run, _cfg(), dec=_Dec(0.1), emb=emb))  # type: ignore[arg-type]
    assert sorted(emb.texts) == sorted(["Військо Запорозьке", "Січ", "Дніпро"])


def _two_windows(monkeypatch, db_session, units) -> None:  # type: ignore[no-untyped-def]
    """Розкладає перші ОЗ і решту по різних вікнах (підміна `load_units`)."""
    real = entities_step.load_units

    def fake(session, run_id, cfg):  # type: ignore[no-untyped-def]
        recs = real(session, run_id, cfg)
        return [dataclasses.replace(r, window=0 if i == 0 else 1) for i, r in enumerate(recs)]

    monkeypatch.setattr(entities_step, "load_units", fake)


def test_entities_step_extracts_mentions_per_window(db_session: Session, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    book, run, units = _setup(
        db_session,
        [
            ("У 1648 р. Хмельницький підняв повстання.", "proposed", [("Хмельницький", "person")]),
            ("У 1654 р. Хмельницький уклав угоду.", "proposed", [("Хмельницький", "person")]),
        ],
    )
    _two_windows(monkeypatch, db_session, units)
    gen = _Gen(db_session.info["spec"])
    run_entities(_ctx(db_session, book, run, _cfg(), gen=gen))  # type: ignore[arg-type]
    db_session.flush()

    assert gen.metas == [("entities", "entity_extractor", "entities@v2")] * 2
    assert gen.models == ["gemini-3.1-flash-lite"] * 2
    assert gen.thinkings == ["minimal"] * 2
    ue = db_session.execute(select(UnitEntity).where(UnitEntity.run_id == run.id)).scalars().all()
    assert len(ue) == 2
    assert all(m.entity_id is not None for m in ue)


def test_entities_step_rerun_is_idempotent(db_session: Session) -> None:
    book, run, _units = _setup(
        db_session,
        [
            ("У 1648 р. Хмельницький підняв повстання.", "proposed", [("Хмельницький", "person")]),
            ("У 1654 р. Хмельницький уклав угоду.", "proposed", [("Хмельницький", "person")]),
        ],
    )
    cfg = _cfg()

    def snapshot() -> tuple[int, int, int]:
        db_session.flush()
        links = db_session.execute(
            select(func.count())
            .select_from(UnitLink)
            .where(UnitLink.run_id == run.id, UnitLink.source == "dates")
        ).scalar_one()
        return (
            _count(db_session, UnitEntity, run.id),
            _count(db_session, BookEntity, run.id),
            links,
        )

    run_entities(_ctx(db_session, book, run, cfg))  # type: ignore[arg-type]
    first = snapshot()
    run_entities(_ctx(db_session, book, run, cfg))  # type: ignore[arg-type]
    assert snapshot() == first == (2, 1, 1)


def test_entities_step_bad_unit_in_response(db_session: Session) -> None:
    book, run, _units = _setup(
        db_session,
        [("У 1648 р. Хмельницький підняв повстання.", "proposed", [])],
    )
    gen = _Gen({})
    gen._responses["entity_extractor"] = lambda _p: MentionsOut(  # type: ignore[assignment,misc]
        units=[
            UnitMentions(
                unit=7,
                mentions=[Mention(surface="Хмельницький", name="Хмельницький", kind="person")],
            )
        ]
    )
    stats = run_entities(_ctx(db_session, book, run, _cfg(), gen=gen))  # type: ignore[arg-type]
    db_session.flush()
    ev = (
        db_session.execute(
            select(ValidationEvent).where(
                ValidationEvent.run_id == run.id, ValidationEvent.kind == "entity_mention_rejected"
            )
        )
        .scalars()
        .all()
    )
    assert [e.payload["reason"] for e in ev] == ["bad_unit"]
    assert ev[0].payload["surface"] == "Хмельницький"
    assert ev[0].payload["unit_id"] is None
    assert ev[0].payload["unit"] == 7
    assert stats["mentions_rejected"] == 1
    assert stats["mentions"] == 0


def test_entities_step_batch_pending_propagates(db_session: Session) -> None:
    book, run, _units = _setup(
        db_session, [("У 1648 р. Хмельницький.", "proposed", [("Хмельницький", "person")])]
    )
    cfg = _cfg()
    cfg.steps["entities"].mode = "batch"  # type: ignore[index]
    gen = _Gen(db_session.info["spec"])
    gen.batch_error = BatchPendingError("job-1", "RUNNING")
    ctx = _ctx(db_session, book, run, cfg, gen=gen)
    ctx.pending_batch_job = "job-1"
    with pytest.raises(BatchPendingError):
        run_entities(ctx)  # type: ignore[arg-type]
    assert gen.batch_jobs == ["job-1"]


def test_entities_step_resumes_from_pending_batch(db_session: Session) -> None:
    book, run, units = _setup(
        db_session, [("У 1648 р. Хмельницький.", "proposed", [("Хмельницький", "person")])]
    )
    cfg = _cfg()
    cfg.steps["entities"].mode = "batch"  # type: ignore[index]
    gen = _Gen(db_session.info["spec"])
    gen.batch_error = BatchPendingError("job-1", "RUNNING")
    ctx = _ctx(db_session, book, run, cfg, gen=gen)
    with pytest.raises(BatchPendingError):
        run_entities(ctx)  # type: ignore[arg-type]
    assert gen.batch_jobs == [None]

    # Відновлення: пакет уже є, крок читає його за ім'ям і пише згадки.
    gen.batch_error = None
    ctx.pending_batch_job = "job-1"
    run_entities(ctx)  # type: ignore[arg-type]
    db_session.flush()
    assert gen.batch_jobs == [None, "job-1"]
    ue = db_session.execute(select(UnitEntity).where(UnitEntity.run_id == run.id)).scalars().all()
    assert len(ue) == 1
    assert ue[0].unit_id == units[0].id
    assert ue[0].entity_id is not None


def test_entities_step_merge_uses_merge_model(db_session: Session) -> None:
    book, run, _units = _setup(
        db_session,
        [
            ("Запорозька Січ мала раду.", "proposed", [("Січ", "org")]),
            ("Січ стояла на Дніпрі.", "proposed", [("Січ", "place")]),
        ],
    )
    seen: list[tuple[str, object]] = []
    ctx = _ctx(db_session, book, run, _cfg(merge_model="merge-x"))
    dec = _Dec()

    def spy(model, thinking=None):  # type: ignore[no-untyped-def]
        seen.append((model, thinking))
        return dec

    ctx.clients.decision_for = spy  # type: ignore[method-assign]
    run_entities(ctx)  # type: ignore[arg-type]
    assert [m for m, _t in seen] == ["merge-x"]
    # Злиття не успадковує thinking light-моделі витягу (до ADR-0011 було None).
    assert [t for _m, t in seen] == [None]
    assert dec.models == ["merge-x"]


def test_entities_step_batch_success_writes_mentions_per_window(
    db_session: Session,
    monkeypatch,  # type: ignore[no-untyped-def]
) -> None:
    book, run, units = _setup(
        db_session,
        [
            ("У 1648 р. Хмельницький підняв повстання.", "proposed", [("Хмельницький", "person")]),
            ("У 1654 р. Переяслав уклав угоду.", "proposed", [("Переяслав", "place")]),
        ],
    )
    _two_windows(monkeypatch, db_session, units)
    cfg = _cfg()
    cfg.steps["entities"].mode = "batch"  # type: ignore[index]
    gen = _Gen(db_session.info["spec"])
    run_entities(_ctx(db_session, book, run, cfg, gen=gen))  # type: ignore[arg-type]
    db_session.flush()

    assert gen.batch_jobs == [None]
    ue = db_session.execute(select(UnitEntity).where(UnitEntity.run_id == run.id)).scalars().all()
    assert len(ue) == 2
    assert {m.unit_id for m in ue} == {u.id for u in units}


@pytest.mark.parametrize("batch", [False, True])
def test_entities_step_contract_through_journaled_clients(
    db_session: Session, journaled_clients, batch: bool
) -> None:  # type: ignore[no-untyped-def]
    """Контракт: крок працює через справжній журнал поверх сирих фейків (`RawResult`)."""
    book, run, _units = _setup(
        db_session,
        [
            (
                "У 1648 р. Богдан Хмельницький підняв повстання.",
                "proposed",
                [("Богдан Хмельницький", "person")],
            ),
            ("У 1654 р. Хмельницький уклав угоду.", "proposed", [("Хмельницький", "person")]),
        ],
    )
    responder = _Gen(db_session.info["spec"])
    raw = RawClients(
        gen=FakeGenerative({"entity_extractor": responder._respond}),  # type: ignore[dict-item]
        dec=FakeDecision(lambda _c, _q: 0.9),
        emb=FakeEmbedding(),
    )
    cfg = _cfg()
    cfg.steps["entities"].mode = "batch" if batch else "standard"  # type: ignore[index]
    ctx = _Ctx(
        session=db_session,
        run=run,
        book=book,
        config=cfg,
        clients=journaled_clients(raw, run.id),
    )
    stats = run_entities(ctx)  # type: ignore[arg-type]
    db_session.flush()

    assert stats["mentions"] == 2
    assert stats["entities"] == 1
    assert stats["precedes"] == 1
