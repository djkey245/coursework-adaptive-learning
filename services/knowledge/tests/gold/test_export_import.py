"""Тести експорту/імпорту еталона та перевірки помилок формату."""

from __future__ import annotations

import uuid

import pytest
import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from al.config import load_config
from al.db.models import Book, Chunk, DocNode, PipelineRun, Sphere, SphereEdge, Unit
from al.gold.export import export_run
from al.gold.importer import GoldFormatError, import_gold
from al.gold.match import match_spheres
from al.gold.metrics import evaluate
from al.graph import load_graph


def _seed_run(session: Session) -> tuple[PipelineRun, list[Sphere], list[SphereEdge]]:
    cfg = load_config()
    book = Book(
        title="Історія України",
        source_path="/tmp/gold.pdf",
        source_sha256=f"gold-{uuid.uuid4().hex}",
        format="pdf",
        language="uk",
    )
    session.add(book)
    session.flush()
    run = PipelineRun(
        book_id=book.id,
        config=cfg.model_dump(mode="json"),
        config_hash="h",
        status="done",
    )
    session.add(run)
    session.flush()

    node = DocNode(
        run_id=run.id,
        level=1,
        ordinal=0,
        title="Р1",
        page_start=1,
        page_end=1,
        char_start=0,
        char_end=100,
        path="Історія > Р1",
    )
    session.add(node)
    session.flush()
    ch = Chunk(
        run_id=run.id,
        doc_node_id=node.id,
        ordinal=0,
        text="Богдан Хмельницький очолив війну у 1648 році.",
        prefix=node.path,
        page_start=1,
        page_end=1,
    )
    session.add(ch)
    session.flush()

    s1 = Sphere(
        run_id=run.id,
        name="Хмельниччина",
        description="Війна 1648",
        language="uk",
        doc_node_id=node.id,
        book_order=0,
    )
    s2 = Sphere(
        run_id=run.id,
        name="Переяславська рада",
        description="Подія 1654",
        language="uk",
        doc_node_id=node.id,
        book_order=1,
    )
    s3 = Sphere(
        run_id=run.id,
        name="Руїна",
        description="Період після 1657",
        language="uk",
        doc_node_id=node.id,
        book_order=2,
    )
    session.add_all([s1, s2, s3])
    session.flush()

    for s in (s1, s2, s3):
        session.add(
            Unit(
                run_id=run.id,
                sphere_id=s.id,
                type="fact",
                text=f"Факт про {s.name}",
                language="uk",
                quote="Богдан Хмельницький",
                evidence_chunk_ids=[ch.id],
            )
        )
    e1 = SphereEdge(
        run_id=run.id, src_id=s1.id, dst_id=s2.id, type="prerequisite", p=0.9, status="proposed"
    )
    e2 = SphereEdge(
        run_id=run.id, src_id=s2.id, dst_id=s3.id, type="prerequisite", p=0.8, status="proposed"
    )
    session.add_all([e1, e2])
    session.flush()
    return run, [s1, s2, s3], [e1, e2]


def test_export_import_unchanged_gives_perfect_f1(db_session: Session) -> None:
    run, _spheres, _edges = _seed_run(db_session)
    yaml_text = export_run(db_session, run.id)
    gold_run = import_gold(db_session, run.id, yaml_text)

    pred_gv = load_graph(db_session, run.id)
    gold_gv = load_graph(db_session, gold_run.id)
    matching = match_spheres(
        pred_gv, gold_gv, session=db_session, pred_run_id=run.id, gold_run_id=gold_run.id
    )
    rep = evaluate(pred_gv, gold_gv, matching)
    assert rep.spheres.precision == 1.0 and rep.spheres.recall == 1.0 and rep.spheres.f1 == 1.0
    assert rep.units.precision == 1.0 and rep.units.recall == 1.0 and rep.units.f1 == 1.0
    assert (
        rep.prerequisites.precision == 1.0
        and rep.prerequisites.recall == 1.0
        and rep.prerequisites.f1 == 1.0
    )


def test_export_import_with_edits_sets_author_origin_and_metrics(
    db_session: Session,
) -> None:
    run, spheres, _edges = _seed_run(db_session)
    raw = yaml.safe_load(export_run(db_session, run.id))

    # Одну сферу (Руїна) відхиляємо, одне ребро відхиляємо, одне нове ребро додаємо
    raw["spheres"][2]["status"] = "rejected"
    raw["prerequisites"][0]["status"] = "rejected"
    raw["prerequisites"].append(
        {"src": spheres[0].name, "dst": spheres[1].name, "p": 1.0, "status": "approved"}
    )
    # Додаємо нове ребро між тими ж сферами в інший бік, щоб перевірити відмінність від оригіналу
    raw["prerequisites"][-1] = {
        "src": str(spheres[1].id),
        "dst": str(spheres[0].id),
        "p": 1.0,
        "status": "approved",
    }

    gold_run = import_gold(db_session, run.id, yaml.safe_dump(raw, allow_unicode=True))
    pred_gv = load_graph(db_session, run.id)
    gold_gv = load_graph(db_session, gold_run.id)
    matching = match_spheres(
        pred_gv, gold_gv, session=db_session, pred_run_id=run.id, gold_run_id=gold_run.id
    )
    rep = evaluate(pred_gv, gold_gv, matching)

    assert rep.spheres.precision == pytest.approx(2 / 3)
    assert rep.prerequisites.precision < 1.0
    assert rep.prerequisites.recall < 1.0

    gold_spheres = (
        db_session.execute(select(Sphere).where(Sphere.run_id == gold_run.id)).scalars().all()
    )
    rejected_sp = next(s for s in gold_spheres if s.status == "rejected")
    assert rejected_sp.origin == "author"

    gold_edges = (
        db_session.execute(select(SphereEdge).where(SphereEdge.run_id == gold_run.id))
        .scalars()
        .all()
    )
    approved_author_edge = next(e for e in gold_edges if e.status == "approved")
    assert approved_author_edge.origin == "author"


def test_import_gold_broken_edge_raises_with_line_and_no_run(db_session: Session) -> None:
    run, _spheres, _edges = _seed_run(db_session)
    yaml_text = export_run(db_session, run.id)
    broken = (
        yaml_text + f"\n  - src: {uuid.uuid4()}\n    dst: {uuid.uuid4()}\n    status: approved\n"
    )

    before_runs = db_session.execute(select(PipelineRun)).scalars().all()
    with pytest.raises(GoldFormatError) as exc_info:
        import_gold(db_session, run.id, broken)
    assert exc_info.value.line > 1
    after_runs = db_session.execute(select(PipelineRun)).scalars().all()
    assert len(after_runs) == len(before_runs)
