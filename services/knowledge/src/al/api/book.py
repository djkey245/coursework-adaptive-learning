"""Читання графа книги: звіт обробки, граф і картка сфери."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from al.api.deps import get_engine
from al.api.errors import ApiError
from al.api.runs import _load_run
from al.db.models import Book, PipelineRun
from al.reader import BadRange, NotPdf, PagesOut, SourceMissing, pdf_excerpt, read_pages
from al.report.build import compute_report_data
from al.roadmap.skills import SkillInfo, load_skills
from al.views import GraphPayload, ReportData, SphereCard, build_graph_payload, build_sphere_card

router = APIRouter(prefix="/runs", tags=["book"])


def ready_run(session: Session, run_id: UUID) -> PipelineRun:
    """Запуск, готовий до читання: 404 `run_not_found`, 409 `run_not_ready`, поки не `done`."""
    run = _load_run(session, run_id)
    if run.status != "done":
        raise ApiError("run_not_ready", "Книга ще обробляється.", status=409)
    return run


@router.get("/{run_id}/report", response_model=ReportData)
def get_report(run_id: UUID, engine: Engine = Depends(get_engine)) -> ReportData:
    with Session(engine) as s:
        ready_run(s, run_id)
        return compute_report_data(s, run_id)


@router.get("/{run_id}/graph", response_model=GraphPayload)
def get_graph(run_id: UUID, engine: Engine = Depends(get_engine)) -> GraphPayload:
    with Session(engine) as s:
        ready_run(s, run_id)
        return build_graph_payload(s, run_id)


@router.get("/{run_id}/spheres/{sphere_id}", response_model=SphereCard)
def get_sphere(run_id: UUID, sphere_id: UUID, engine: Engine = Depends(get_engine)) -> SphereCard:
    with Session(engine) as s:
        ready_run(s, run_id)
        card = build_sphere_card(s, run_id, sphere_id)
        if card is None:
            raise ApiError("sphere_not_found", "Тему не знайдено.", status=404)
        return card


@router.get("/{run_id}/skills", response_model=list[SkillInfo])
def get_skills(run_id: UUID, engine: Engine = Depends(get_engine)) -> list[SkillInfo]:
    """Навички книги; для запусків без кроку `skills` — порожній список."""
    with Session(engine) as s:
        ready_run(s, run_id)
        return load_skills(s, run_id)


def _book_of(session: Session, run: PipelineRun) -> Book:
    book = session.get(Book, run.book_id)
    if book is None:
        raise ApiError("run_not_found", "Запуск не знайдено.", status=404)
    return book


@router.get("/{run_id}/pages", response_model=PagesOut)
def get_pages(
    run_id: UUID,
    start: int = Query(ge=1),
    end: int = Query(ge=1),
    engine: Engine = Depends(get_engine),
) -> PagesOut:
    """Текст сторінок `[start; end]` для читалки (EPUB чи PDF без оригіналу)."""
    with Session(engine) as s:
        run = ready_run(s, run_id)
        try:
            return read_pages(s, run, _book_of(s, run), start, end)
        except BadRange as exc:
            raise ApiError("bad_range", str(exc)) from None


@router.get(
    "/{run_id}/pages.pdf",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}}},
)
def get_pages_pdf(
    run_id: UUID,
    start: int = Query(ge=1),
    end: int = Query(ge=1),
    engine: Engine = Depends(get_engine),
) -> Response:
    """Сторінки `[start; end]` оригінального PDF: читалка показує їх із рисунками й версткою."""
    with Session(engine) as s:
        book = _book_of(s, ready_run(s, run_id))
    try:
        data = pdf_excerpt(book, start, end)
    except NotPdf:
        raise ApiError("not_pdf", "Книга не у форматі PDF.", status=409) from None
    except SourceMissing:
        raise ApiError("source_missing", "Файл книги не знайдено.", status=410) from None
    except BadRange as exc:
        raise ApiError("bad_range", str(exc)) from None
    return Response(content=data, media_type="application/pdf")
