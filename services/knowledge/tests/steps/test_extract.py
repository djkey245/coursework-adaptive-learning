"""Тести кроку extract: сфери, ОЗ, перевірка chunk_id та цитати."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from al.config import RunConfig, load_config
from al.db.models import Book, Chunk, DocNode, PipelineRun, Sphere, Unit, ValidationEvent
from al.llm.base import Clients
from al.llm.fakes import FakeDecision, FakeEmbedding, FakeGenerative
from al.steps.extract import ExtractOut, SphereOut, UnitOut, run_extract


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
            ValidationEvent(run_id=self.run.id, step="extract", kind=kind, payload=payload)
        )


def _setup(session: Session, num_chapters: int = 1) -> tuple[_Ctx, list[Chunk]]:
    cfg = load_config()
    book = Book(
        title="Історія",
        source_path="/tmp/h.pdf",
        source_sha256=f"extract-sha-{uuid.uuid4().hex}",
        format="pdf",
        language="uk",
    )
    session.add(book)
    session.flush()
    run = PipelineRun(book_id=book.id, config={}, config_hash="h", status="running")
    session.add(run)
    session.flush()

    root = DocNode(
        run_id=run.id,
        level=0,
        ordinal=0,
        title="Історія",
        page_start=1,
        page_end=num_chapters,
        char_start=0,
        char_end=1000,
        path="Історія",
    )
    session.add(root)
    session.flush()

    chunks: list[Chunk] = []
    for i in range(num_chapters):
        node = DocNode(
            run_id=run.id,
            parent_id=root.id,
            level=1,
            ordinal=i + 1,
            title=f"Розділ {i + 1}",
            page_start=i + 1,
            page_end=i + 1,
            char_start=i * 100,
            char_end=(i + 1) * 100,
            path=f"Історія > Розділ {i + 1}",
        )
        session.add(node)
        session.flush()
        ch = Chunk(
            run_id=run.id,
            doc_node_id=node.id,
            ordinal=i,
            text=f"У {1648 + i} році відбулися важливі події розділу {i + 1}. Козаки перемогли.",
            prefix=node.path,
            page_start=i + 1,
            page_end=i + 1,
            embedding=[0.0] * 1536,
        )
        session.add(ch)
        session.flush()
        chunks.append(ch)

    fake_emb = FakeEmbedding()

    class _GenWrap:
        def __init__(self, inner):
            self.inner = inner

        def generate(self, prompt, schema, *, model, meta, thinking=None):
            return self.inner.generate(prompt, schema, model=model, meta=meta).value

        def generate_batch(
            self, prompts, schema, *, model, meta, thinking=None, job_name=None, wait=True
        ):
            return [
                self.generate(p, schema, model=model, meta=meta, thinking=thinking) for p in prompts
            ]

    class _EmbWrap:
        def embed(self, texts, *, task, model, meta, dim=1536):
            return fake_emb.embed(texts, task=task, model=model, meta=meta, dim=dim).value

        def embed_batch(self, texts, *, task, model, meta, dim=1536, job_name=None, wait=True):
            return fake_emb.embed(texts, task=task, model=model, meta=meta, dim=dim).value

    ctx = _Ctx(
        session=session,
        run=run,
        book=book,
        config=cfg,
        clients=Clients(gen=_GenWrap(FakeGenerative()), dec=FakeDecision(), emb=_EmbWrap()),  # type: ignore[arg-type]
        source_path=Path("/tmp/h.pdf"),
    )
    return ctx, chunks


def test_extract_valid_spheres_and_units(db_session: Session) -> None:
    ctx, chunks = _setup(db_session, num_chapters=1)
    fake_gen = FakeGenerative(
        {
            "extractor": lambda _p: ExtractOut(
                spheres=[
                    SphereOut(
                        name="Хмельниччина",
                        description="Війна 1648 року",
                        units=[
                            UnitOut(
                                type="fact",
                                text="Війна почалася у 1648 році",
                                ev=["c1"],
                                quote_start="У 1648 році відбулися важливі події",
                            ),
                            UnitOut(
                                type="fact",
                                text="Козаки здобули перемогу",
                                ev=["c1"],
                                quote_start="Козаки перемогли.",
                            ),
                        ],
                    ),
                    SphereOut(
                        name="Козацьке військо",
                        description="Організація війська",
                        units=[
                            UnitOut(
                                type="principle",
                                text="Перемога залежала від козаків",
                                ev=["c1"],
                                quote_start="Козаки перемогли",
                            ),
                            UnitOut(
                                type="procedure",
                                text="Порядок дій у бою",
                                ev=["c1"],
                                quote_start="важливі події розділу 1",
                            ),
                        ],
                    ),
                ]
            )
        }
    )
    ctx.clients.gen = type(ctx.clients.gen)(fake_gen)  # type: ignore[call-arg]
    stats = run_extract(ctx)  # type: ignore[arg-type]
    db_session.flush()

    assert stats["spheres"] == 2
    assert stats["units"] == 4
    spheres = (
        db_session.execute(
            select(Sphere).where(Sphere.run_id == ctx.run.id).order_by(Sphere.book_order)
        )
        .scalars()
        .all()
    )
    assert [s.book_order for s in spheres] == [0, 1]
    units = db_session.execute(select(Unit).where(Unit.run_id == ctx.run.id)).scalars().all()
    assert len(units) == 4
    assert all(u.status == "proposed" for u in units)
    assert all(u.evidence_chunk_ids == [chunks[0].id] for u in units)
    by_text = {u.text: u.quote for u in units}
    # Без quote_end якір розгортається до одного повного речення тексту книги.
    assert by_text["Війна почалася у 1648 році"] == "У 1648 році відбулися важливі події розділу 1."
    assert by_text["Козаки здобули перемогу"] == "Козаки перемогли."


def test_extract_prompt_uses_stable_short_labels(db_session: Session) -> None:
    ctx, chunks = _setup(db_session, num_chapters=1)
    prompts: list[str] = []

    def _capture(prompt: str) -> ExtractOut:
        prompts.append(prompt)
        return ExtractOut(spheres=[])

    ctx.clients.gen = type(ctx.clients.gen)(FakeGenerative({"extractor": _capture}))  # type: ignore[call-arg]
    run_extract(ctx)  # type: ignore[arg-type]
    assert "[c1 | стор. 1-1]" in prompts[0]
    assert str(chunks[0].id) not in prompts[0]


def test_extract_invalid_evidence_and_quote_not_found(db_session: Session) -> None:
    """Review Focus 2: неіснуючі або порожні evidence_chunk_ids та вигадані цитати відхиляються."""
    ctx, chunks = _setup(db_session, num_chapters=1)
    fake_gen = FakeGenerative(
        {
            "extractor": lambda _p: ExtractOut(
                spheres=[
                    SphereOut(
                        name="Сфера тест",
                        description="Опис",
                        units=[
                            UnitOut(
                                type="fact",
                                text="ОЗ з вигаданим ID",
                                ev=["c9"],
                                quote_start="Козаки перемогли.",
                            ),
                            UnitOut(
                                type="fact",
                                text="ОЗ з порожнім списком",
                                ev=[],
                                quote_start="Козаки перемогли.",
                            ),
                            UnitOut(
                                type="fact",
                                text="ОЗ з неіснуючою цитатою",
                                ev=["c1"],
                                quote_start="Цієї цитати взагалі немає у фрагменті",
                            ),
                        ],
                    )
                ]
            )
        }
    )
    ctx.clients.gen = type(ctx.clients.gen)(fake_gen)  # type: ignore[call-arg]
    stats = run_extract(ctx)  # type: ignore[arg-type]
    db_session.flush()

    assert stats["rejected_units"] == 3
    units = db_session.execute(select(Unit).where(Unit.run_id == ctx.run.id)).scalars().all()
    reasons = sorted(u.status_reason or "" for u in units)
    assert reasons == ["invalid_evidence", "invalid_evidence", "quote_not_found"]
    assert all(u.status == "rejected" for u in units)

    events = (
        db_session.execute(select(ValidationEvent).where(ValidationEvent.run_id == ctx.run.id))
        .scalars()
        .all()
    )
    kinds = [e.kind for e in events]
    assert kinds.count("invalid_evidence") == 2
    assert kinds.count("quote_not_found") == 1
    assert kinds.count("empty_sphere") == 1


def test_extract_calls_once_per_level1_node(db_session: Session) -> None:
    """Старий режим (без max_pages): виклик на кожен вузол рівня 1."""
    ctx, chunks = _setup(db_session, num_chapters=3)
    ctx.config.steps["extract"].params.pop("max_pages", None)
    fake_gen = FakeGenerative({"extractor": lambda _p: ExtractOut(spheres=[])})
    ctx.clients.gen = type(ctx.clients.gen)(fake_gen)  # type: ignore[call-arg]
    run_extract(ctx)  # type: ignore[arg-type]

    assert len(fake_gen.calls) == 3
    assert all(role == "extractor" for _step, role, _p in fake_gen.calls)


def test_extract_windows_merge_small_sections(db_session: Session) -> None:
    """Логічні вікна (ADR-0009): три розділи по сторінці вміщаються в одне вікно ≤3 с."""
    ctx, chunks = _setup(db_session, num_chapters=3)
    ctx.config.steps["extract"].params["max_pages"] = 3
    fake_gen = FakeGenerative({"extractor": lambda _p: ExtractOut(spheres=[])})
    ctx.clients.gen = type(ctx.clients.gen)(fake_gen)  # type: ignore[call-arg]
    run_extract(ctx)  # type: ignore[arg-type]
    assert len(fake_gen.calls) == 1
    ctx.config.steps["extract"].params["max_pages"] = 1
    fake_gen.calls.clear()
    run_extract(ctx)  # type: ignore[arg-type]
    assert len(fake_gen.calls) == 3


def test_extract_splits_oversized_node_into_several_calls(db_session: Session) -> None:
    """Вузол понад max_call_chars ділиться за чанками, а не йде одним викликом."""
    ctx, chunks = _setup(db_session, num_chapters=1)
    node_id = chunks[0].doc_node_id
    for j in range(1, 5):
        db_session.add(
            Chunk(
                run_id=ctx.run.id,
                doc_node_id=node_id,
                ordinal=j,
                text=f"Додатковий фрагмент {j}. " * 20,
                prefix="Історія > Розділ 1",
                page_start=1,
                page_end=1,
                embedding=[0.0] * 1536,
            )
        )
    db_session.flush()
    ctx.config.steps["extract"].params["max_call_chars"] = 1000
    fake_gen = FakeGenerative({"extractor": lambda _p: ExtractOut(spheres=[])})
    ctx.clients.gen = type(ctx.clients.gen)(fake_gen)  # type: ignore[call-arg]
    run_extract(ctx)  # type: ignore[arg-type]

    prompts = [p for _s, role, p in fake_gen.calls if role == "extractor"]
    assert len(prompts) == 2  # чанки ≈75 + 4×460 символів: групи 995 і 920 ≤ 1000
    joined = "\n".join(prompts)
    for j in range(1, 5):
        assert f"Додатковий фрагмент {j}." in joined


def _add_long_chunks(db_session: Session, ctx: _Ctx, node_id: uuid.UUID, total_chars: int) -> None:
    piece = "Текст підручника про події та процеси. " * 50
    for j in range(total_chars // len(piece) + 1):
        db_session.add(
            Chunk(
                run_id=ctx.run.id,
                doc_node_id=node_id,
                ordinal=100 + j,
                text=piece,
                prefix="Історія > Розділ 1",
                page_start=1,
                page_end=1,
                embedding=[0.0] * 1536,
            )
        )
    db_session.flush()


def test_extract_fails_on_sparse_graph(db_session: Session) -> None:
    """Майже порожній граф на великій книзі — провал кроку, а не тихий done."""
    from al.steps.extract import SparseExtraction

    ctx, chunks = _setup(db_session, num_chapters=1)
    _add_long_chunks(db_session, ctx, chunks[0].doc_node_id, 120_000)
    fake_gen = FakeGenerative({"extractor": lambda _p: ExtractOut(spheres=[])})
    ctx.clients.gen = type(ctx.clients.gen)(fake_gen)  # type: ignore[call-arg]
    with pytest.raises(SparseExtraction, match="сфер на 100 тис. символів"):
        run_extract(ctx)  # type: ignore[arg-type]


def test_extract_density_check_skips_small_books(db_session: Session) -> None:
    ctx, _chunks = _setup(db_session, num_chapters=2)
    fake_gen = FakeGenerative({"extractor": lambda _p: ExtractOut(spheres=[])})
    ctx.clients.gen = type(ctx.clients.gen)(fake_gen)  # type: ignore[call-arg]
    stats = run_extract(ctx)  # type: ignore[arg-type]
    assert stats["spheres"] == 0


def test_extract_definition_type_and_multi_sentence_quote(db_session: Session) -> None:
    ctx, _chunks = _setup(db_session, num_chapters=1)
    fake_gen = FakeGenerative(
        {
            "extractor": lambda _p: ExtractOut(
                spheres=[
                    SphereOut(
                        name="Хмельниччина",
                        description="Війна 1648 року",
                        units=[
                            UnitOut(
                                type="definition",
                                text="Події 1648 року завершилися перемогою козаків",
                                ev=["c1"],
                                quote_start="У 1648 році відбулися",
                                quote_end="Козаки перемогли",
                            )
                        ],
                    )
                ]
            )
        }
    )
    ctx.clients.gen = type(ctx.clients.gen)(fake_gen)  # type: ignore[call-arg]
    run_extract(ctx)  # type: ignore[arg-type]
    db_session.flush()
    unit = db_session.execute(select(Unit).where(Unit.run_id == ctx.run.id)).scalar_one()
    assert unit.type == "definition"
    assert unit.status == "proposed"
    assert unit.quote == "У 1648 році відбулися важливі події розділу 1. Козаки перемогли."


def test_extract_quote_min_sentences_param(db_session: Session) -> None:
    ctx, _chunks = _setup(db_session, num_chapters=1)
    ctx.config.steps["extract"].params["quote_min_sentences"] = 2
    fake_gen = FakeGenerative(
        {
            "extractor": lambda _p: ExtractOut(
                spheres=[
                    SphereOut(
                        name="Хмельниччина",
                        description="Війна 1648 року",
                        units=[
                            UnitOut(
                                type="fact",
                                text="Війна почалася у 1648 році",
                                ev=["c1"],
                                quote_start="У 1648 році відбулися",
                            )
                        ],
                    )
                ]
            )
        }
    )
    ctx.clients.gen = type(ctx.clients.gen)(fake_gen)  # type: ignore[call-arg]
    run_extract(ctx)  # type: ignore[arg-type]
    db_session.flush()
    unit = db_session.execute(select(Unit).where(Unit.run_id == ctx.run.id)).scalar_one()
    assert unit.quote == "У 1648 році відбулися важливі події розділу 1. Козаки перемогли."


@pytest.mark.parametrize(("batch_min", "expected"), [(None, "embed"), (1, "embed_batch")])
def test_extract_sphere_embeddings_sync_below_batch_min(
    db_session: Session, batch_min: int | None, expected: str
) -> None:
    """Кількасот назв сфер — синхронно навіть у batch-режимі (окрема batch-задача ≈2 хв)."""
    ctx, _chunks = _setup(db_session, num_chapters=1)
    assert ctx.config.steps["chunk_index"].mode == "batch"
    if batch_min is not None:
        ctx.config.steps["extract"].params["sphere_embed_batch_min"] = batch_min
    fake_gen = FakeGenerative(
        {
            "extractor": lambda _p: ExtractOut(
                spheres=[SphereOut(name="Сфера", description="Опис", units=[])]
            )
        }
    )
    ctx.clients.gen = type(ctx.clients.gen)(fake_gen)  # type: ignore[call-arg]
    used: list[str] = []
    inner = ctx.clients.emb

    class _Spy:
        def embed(self, texts, **kw):  # type: ignore[no-untyped-def]
            used.append("embed")
            return inner.embed(texts, **kw)

        def embed_batch(self, texts, **kw):  # type: ignore[no-untyped-def]
            used.append("embed_batch")
            return inner.embed_batch(texts, **kw)

    ctx.clients.emb = _Spy()  # type: ignore[assignment]
    stats = run_extract(ctx)  # type: ignore[arg-type]
    assert stats["spheres"] == 1
    assert used == [expected]


def test_extract_skips_service_sections(db_session: Session) -> None:
    """Передмова, подяки, відповіді — не навчальний матеріал: в extract не йдуть."""
    ctx, chunks = _setup(db_session, num_chapters=3)
    ctx.config.steps["extract"].params.pop("max_pages", None)
    nodes = {n.id: n for n in db_session.execute(select(DocNode)).scalars()}
    nodes[chunks[0].doc_node_id].title = "Предисловие"
    nodes[chunks[2].doc_node_id].title = "Ответы к упражнениям"
    db_session.flush()
    fake_gen = FakeGenerative({"extractor": lambda _p: ExtractOut(spheres=[])})
    ctx.clients.gen = type(ctx.clients.gen)(fake_gen)  # type: ignore[call-arg]
    stats = run_extract(ctx)  # type: ignore[arg-type]

    assert len(fake_gen.calls) == 1
    assert "розділу 2" in fake_gen.calls[0][2]
    assert stats["service_chunks_skipped"] == 2
