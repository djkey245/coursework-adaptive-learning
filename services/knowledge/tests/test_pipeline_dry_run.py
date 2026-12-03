"""Повний конвеєр у dry-run на синтетичному PDF: усі кроки до `done` без платних викликів."""

from __future__ import annotations

from pathlib import Path

import pymupdf
from sqlalchemy import Engine, func, select

from al.config import PIPELINE_STEPS, load_config
from al.db.models import Chunk, LlmCall, Sphere, SphereEdge, Unit
from al.db.session import session_scope
from al.graph import load_graph
from al.pipeline import create_run, get_or_create_book, make_clients, run_pipeline
from al.roadmap.targets import select_targets

TEXT = (
    "Змінна — це ім'я, яке посилається на значення. Оператор присвоєння створює нові змінні. "
    "Вираз поєднує значення, змінні й оператори. Кожен вираз обчислюється інтерпретатором. "
    "Функція — це іменована послідовність інструкцій. Виклик функції виконує її тіло. "
    "Аргументи передають значення у функцію. Результат функція повертає оператором return. "
    "Умовний оператор виконує код, коли умова істинна. Цикл повторює блок інструкцій. "
    "Рядок — це послідовність символів. Список — це послідовність значень будь-якого типу."
)


def _make_pdf(path: Path) -> None:
    doc = pymupdf.open()
    for i in range(40):
        page = doc.new_page()
        page.insert_htmlbox(
            (50, 50, 540, 780),
            f"<h1>Розділ {i // 10 + 1}</h1><p>{TEXT} Сторінка {i + 1}. {TEXT}</p>",
        )
    doc.save(str(path))
    doc.close()


def test_full_pipeline_dry_run_reaches_done(clean_db: Engine, tmp_path: Path) -> None:
    pdf = tmp_path / "book.pdf"
    _make_pdf(pdf)
    cfg = load_config()
    with session_scope(clean_db) as s:
        book = get_or_create_book(s, pdf, title="Синтетична книга")
        run_id = create_run(s, book, cfg).id

    res = run_pipeline(clean_db, run_id, lambda rid: make_clients(clean_db, rid, cfg, dry_run=True))

    failed = {k: v for k, v in (res.steps or {}).items() if v.get("status") != "done"}
    assert res.status == "done", failed
    assert set(res.steps) == set(PIPELINE_STEPS)
    with session_scope(clean_db) as s:
        assert s.scalar(select(func.count()).select_from(Chunk).where(Chunk.run_id == run_id)) > 0
        assert s.scalar(select(func.count()).select_from(Sphere).where(Sphere.run_id == run_id)) > 0
        assert s.scalar(select(func.count()).select_from(Unit).where(Unit.run_id == run_id)) > 0
        edges = s.scalar(
            select(func.count()).select_from(SphereEdge).where(SphereEdge.run_id == run_id)
        )
        models = set(s.scalars(select(LlmCall.model).where(LlmCall.run_id == run_id)))
    assert edges > 0
    assert models
    assert all(m.startswith("dry-run:") for m in models), models


def test_dry_run_targets_are_selective(clean_db: Engine, tmp_path: Path) -> None:
    """Фейковий decision обирає частину сфер: ціль не «нечітка» і не порожня."""
    pdf = tmp_path / "book.pdf"
    _make_pdf(pdf)
    cfg = load_config()
    with session_scope(clean_db) as s:
        book = get_or_create_book(s, pdf, title="Синтетична книга")
        run_id = create_run(s, book, cfg).id
    clients = make_clients(clean_db, run_id, cfg, dry_run=True)
    run_pipeline(clean_db, run_id, lambda _rid: clients)
    with session_scope(clean_db) as s:
        graph = load_graph(s, run_id)
    res = select_targets("Навчитися програмувати", graph, clients.dec, cfg.roadmap)
    assert res.spheres
    assert not res.needs_clarification


def test_dry_run_funnel_question_passes_verification(clean_db: Engine, tmp_path: Path) -> None:
    """Фейкове питання воронки проходить перевірку: правильний варіант — 0."""
    from al.funnel.questions import question_for

    pdf = tmp_path / "book.pdf"
    _make_pdf(pdf)
    cfg = load_config()
    with session_scope(clean_db) as s:
        book = get_or_create_book(s, pdf, title="Синтетична книга")
        run_id = create_run(s, book, cfg).id
    clients = make_clients(clean_db, run_id, cfg, dry_run=True)
    run_pipeline(clean_db, run_id, lambda _rid: clients)
    with session_scope(clean_db) as s:
        graph = load_graph(s, run_id)
    sphere = next(sp for sp in graph.spheres.values() if sp.units)
    q = question_for(sphere, {}, clients.gen, clients.dec, gen_model="m", dec_model="m")
    assert q is not None
    assert q.correct_index == 0
