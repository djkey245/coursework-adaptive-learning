"""Пакети питань тесту рівня за змістом книги; стан учня приходить у запиті."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from al.api.deps import ClientsFactory, get_clients_factory, get_engine
from al.api.errors import ApiError
from al.api.learner import Purpose
from al.config import RunConfig
from al.db.models import Book, PipelineRun
from al.llm.base import Clients
from al.pipeline import make_clients
from al.quiz.batch import HistoryItem, QuizQuestion, QuizUnavailable, make_batch
from al.quiz.resolve import normalize_history
from al.quiz.sources import load_sections
from al.quiz.topic import SphereNotFound, TopicQuestion, make_topic_quiz

router = APIRouter(prefix="/runs/{run_id}", tags=["quiz"])

RETRY_AFTER_SECONDS = 15
MSG_RUN_FAILED = "Обробка книги завершилась помилкою."
MSG_UNAVAILABLE = "Не вдалося скласти питання за змістом книги."


class QuizBatchIn(BaseModel):
    goal: str = Field(min_length=1)
    purpose: Purpose | None = None
    history: list[HistoryItem] = Field(default_factory=list)
    size: int = Field(default=4, ge=1, le=8)
    first: bool = False


class QuizBatchOut(BaseModel):
    status: Literal["ok", "not_ready"]
    questions: list[QuizQuestion] | None = None
    budget: int | None = None
    # Скільки питань учень має пройти обов'язково, навіть якщо книгу вже оброблено (ADR-0026).
    required: int | None = None
    retry_after: int | None = None


class Chapter(BaseModel):
    anchor: str
    title: str


class ChaptersOut(BaseModel):
    status: Literal["ok", "not_ready"]
    chapters: list[Chapter] = Field(default_factory=list)


def _clients(
    factory: ClientsFactory | None, engine: Engine, run_id: UUID, cfg: RunConfig
) -> Clients:
    if factory is not None:
        return factory(run_id, cfg)
    return make_clients(engine, run_id, cfg)


def _budget(cfg: RunConfig) -> tuple[int, int]:
    """Межа питань і скільки з них обов'язкові (ADR-0026).

    Обов'язкові `min_questions` учень проходить завжди. Додаткові, до `max_questions` разом,
    Laravel замовляє лише поки книга обробляється: швидка обробка — коротший тест.
    """
    quiz = cfg.quiz
    return max(quiz.min_questions, quiz.max_questions), quiz.min_questions


@router.get("/quiz/chapters", response_model=ChaptersOut)
def get_quiz_chapters(run_id: UUID, engine: Engine = Depends(get_engine)) -> ChaptersOut:
    """Розділи першого рівня зі змісту книги: учень позначає ті, що вже знає.

    Доступні ще під час обробки: з дерева запуску, а до нього — із закладок PDF чи навігації EPUB.
    """
    with Session(engine) as s:
        run = s.get(PipelineRun, run_id)
        book = s.get(Book, run.book_id) if run is not None else None
        if run is None or book is None:
            raise ApiError("run_not_found", "Запуск не знайдено.", status=404)
        sections = load_sections(s, run, book)
    if sections is None:
        return ChaptersOut(status="not_ready")
    top = min((sec.level for sec in sections), default=1)
    return ChaptersOut(
        status="ok",
        chapters=[
            Chapter(anchor=sec.anchor, title=sec.title) for sec in sections if sec.level == top
        ],
    )


@router.post("/quiz/batch", response_model=QuizBatchOut, response_model_exclude_none=True)
def post_quiz_batch(
    run_id: UUID,
    body: QuizBatchIn,
    engine: Engine = Depends(get_engine),
    factory: ClientsFactory | None = Depends(get_clients_factory),
) -> QuizBatchOut:
    with Session(engine) as s:
        run = s.get(PipelineRun, run_id)
        if run is None:
            raise ApiError("run_not_found", "Запуск не знайдено.", status=404)
        if run.status == "failed":
            raise ApiError("run_failed", MSG_RUN_FAILED, status=409)
        book = s.get(Book, run.book_id)
        if book is None:
            raise ApiError("run_not_found", "Запуск не знайдено.", status=404)
        cfg = RunConfig.model_validate(run.config)
        sections = load_sections(s, run, book)
        if sections is None:
            return QuizBatchOut(status="not_ready", retry_after=RETRY_AFTER_SECONDS)
        anchors = normalize_history(s, run_id, [h.anchor for h in body.history])
        history = [
            h.model_copy(update={"anchor": a}) for h, a in zip(body.history, anchors, strict=True)
        ]
        clients = _clients(factory, engine, run_id, cfg)
        try:
            # Текст розділів із дерева читається лениво з цієї сесії, тож вона відкрита до кінця.
            questions = make_batch(
                sections,
                body.goal,
                body.purpose,
                history,
                body.size,
                clients.gen,
                cfg,
                language=book.language or "uk",
            )
        except QuizUnavailable:
            raise ApiError("quiz_unavailable", MSG_UNAVAILABLE) from None
        budget, required = _budget(cfg) if body.first else (None, None)
    return QuizBatchOut(status="ok", questions=questions, budget=budget, required=required)


class TopicQuizIn(BaseModel):
    size: int = Field(default=5, ge=1, le=8)


class TopicQuizOutApi(BaseModel):
    questions: list[TopicQuestion]


@router.post("/spheres/{sphere_id}/quiz", response_model=TopicQuizOutApi)
def post_topic_quiz(
    run_id: UUID,
    sphere_id: UUID,
    body: TopicQuizIn,
    engine: Engine = Depends(get_engine),
    factory: ClientsFactory | None = Depends(get_clients_factory),
) -> TopicQuizOutApi:
    """Короткий квіз за темою готової книги; на роадмап не впливає."""
    with Session(engine) as s:
        run = s.get(PipelineRun, run_id)
        if run is None:
            raise ApiError("run_not_found", "Запуск не знайдено.", status=404)
        if run.status != "done":
            raise ApiError("run_not_ready", "Книга ще обробляється.", status=409)
        book = s.get(Book, run.book_id)
        cfg = RunConfig.model_validate(run.config)
        clients = _clients(factory, engine, run_id, cfg)
        try:
            questions = make_topic_quiz(
                s,
                run_id,
                sphere_id,
                body.size,
                clients.gen,
                cfg,
                language=(book.language if book else None) or "uk",
            )
        except SphereNotFound:
            raise ApiError("sphere_not_found", "Тему не знайдено.", status=404) from None
        except QuizUnavailable:
            raise ApiError("quiz_unavailable", "Не вдалося скласти питання за темою.") from None
    return TopicQuizOutApi(questions=questions)
