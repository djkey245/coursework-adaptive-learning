"""Запуски конвеєра: завантаження книги, статус, повтор."""

from __future__ import annotations

import logging
import time
import zipfile
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, UploadFile
from pydantic import BaseModel
from sqlalchemy import Engine, select, update
from sqlalchemy.orm import Session

from al.api.deps import ClientsFactory, get_clients_factory, get_engine
from al.api.errors import ApiError
from al.config import RunConfig, config_hash, load_config, required_steps
from al.db.models import Book, PipelineRun
from al.estimate import CostEstimate, estimate
from al.eta import expected_seconds
from al.eta_history import load_calibration
from al.ingest.model import BookTooLarge, RawDocument, ScanNotSupported
from al.llm.base import Clients
from al.pipeline import create_run as create_pipeline_run
from al.pipeline import get_or_create_book, make_clients
from al.profile import (
    PROFILE_MODEL,
    PROFILE_PROMPT,
    PROFILES,
    ProfileChoice,
    detect_profile,
)
from al.progress import ProgressTracker, RunError, RunProgress, queue_position, queue_wait_seconds
from al.steps.ingest import check_size, check_text_layer, read_document
from al.storage import store_upload

log = logging.getLogger(__name__)

router = APIRouter(prefix="/runs", tags=["runs"])

INTAKE_CLAIM = "api-intake"
INTAKE_LEASE = timedelta(seconds=300)
MAX_UPLOAD_BYTES = 200 * 1024 * 1024

MSG_UNSUPPORTED = "Підтримуються лише PDF з текстовим шаром та EPUB."
MSG_SCAN = "Схоже, це скан без текстового шару. Такі файли поки не підтримуються."
MSG_COST = "Оцінка вартості обробки перевищує ліміт."


class CreateRunOut(BaseModel):
    run_id: UUID
    book_id: UUID
    estimate: CostEstimate
    profile: ProfileChoice
    progress: RunProgress


def detect_format(data: bytes) -> Literal["pdf", "epub"] | None:
    """Формат за вмістом: PDF за `%PDF-`, EPUB — zip із `mimetype` `application/epub+zip`."""
    if data[:5] == b"%PDF-":
        return "pdf"
    if data[:2] == b"PK" and zipfile.is_zipfile(BytesIO(data)):
        try:
            with zipfile.ZipFile(BytesIO(data)) as z:
                if z.read("mimetype").strip() == b"application/epub+zip":
                    return "epub"
        except (KeyError, zipfile.BadZipFile, OSError):
            return None
    return None


def _read_upload(file: UploadFile) -> tuple[bytes, Literal["pdf", "epub"]]:
    data = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise ApiError("payload_too_large", "Файл завеликий.", status=413)
    fmt = detect_format(data)
    if fmt is None:
        raise ApiError("unsupported_format", MSG_UNSUPPORTED)
    return data, fmt


def _load_validated(path: Path, cfg: RunConfig) -> RawDocument:
    try:
        doc = read_document(path)
    except Exception as exc:
        log.info("Не вдалося прочитати документ %s: %s", path.name, exc)
        raise ApiError("unsupported_format", MSG_UNSUPPORTED) from exc
    try:
        check_size(doc, cfg.limits)
    except BookTooLarge as exc:
        raise ApiError(
            "book_too_large",
            f"Книга завелика для обробки: {exc.pages} {exc.unit}, а обробляємо до {exc.limit} {exc.unit}",
            details={
                "size": exc.pages,
                "limit": exc.limit,
                "unit": exc.unit,
                "max_pages": cfg.limits.max_pages,
                "max_chars": cfg.limits.max_chars,
            },
        ) from exc
    try:
        check_text_layer(doc)
    except ScanNotSupported as exc:
        raise ApiError("scan_not_supported", MSG_SCAN) from exc
    return doc


def _choose_profile(
    doc: RawDocument,
    requested: str,
    run_id: UUID,
    cfg_default: RunConfig,
    engine: Engine,
    factory: ClientsFactory | None,
) -> ProfileChoice:
    if requested != "auto":
        return ProfileChoice(value=requested, source="explicit")  # type: ignore[arg-type]
    clients: Clients = (
        factory(run_id, cfg_default)
        if factory is not None
        else make_clients(engine, run_id, cfg_default)
    )
    try:
        return detect_profile(doc, clients.dec, model=PROFILE_MODEL, prompt_ref=PROFILE_PROMPT)
    except Exception as exc:
        log.error("Автовизначення профілю не вдалося: %s", type(exc).__name__)
        raise ProfileDetectionFailed from exc


class ProfileDetectionFailed(Exception):
    """Decision-виклик автовизначення профілю завершився помилкою."""


MSG_INTAKE = "Не вдалося прийняти книгу. Спробуйте завантажити ще раз."
MSG_DETECT = (
    "Не вдалося автоматично визначити тип книги. Спробуйте ще раз або оберіть профіль вручну."
)


def _fail_intake(engine: Engine, run_id: UUID, code: str, message: str) -> None:
    """Позначає запуск `failed` і знімає claim, щоб воркер його не підхопив."""
    try:
        with Session(engine) as s:
            run = s.get(PipelineRun, run_id)
            if run is not None and run.status == "pending":
                run.status = "failed"
                run.claimed_by = None
                run.lease_until = None
                s.commit()
        ProgressTracker(engine, run_id).run_status(
            "failed", RunError(step=None, code=code, message=message, retryable=False)
        )
    except Exception as exc:
        log.error("Не вдалося позначити запуск %s як failed: %s", run_id, type(exc).__name__)


@router.post("", status_code=202, response_model=CreateRunOut)
def create_run(
    file: Annotated[UploadFile, File()],
    profile: Annotated[Literal["auto", "default", "humanities"], Form()] = "auto",
    title: Annotated[str | None, Form()] = None,
    engine: Engine = Depends(get_engine),
    factory: ClientsFactory | None = Depends(get_clients_factory),
) -> CreateRunOut:
    cfg_default = load_config(PROFILES["default"])
    data, fmt = _read_upload(file)
    path = store_upload(data, fmt)
    parse_started = time.perf_counter()
    try:
        doc = _load_validated(path, cfg_default)
    except ApiError as err:
        if err.code == "unsupported_format":
            # Файл книги, що вже є в БД, не видаляємо: він за тим самим sha256.
            with Session(engine) as s:
                known = s.execute(select(Book.id).where(Book.source_sha256 == path.stem)).first()
            if known is None:
                path.unlink(missing_ok=True)
        raise

    # Крок ingest читає той самий файл: виміряний час розбору — його прогноз (ADR-0019).
    parse_seconds = time.perf_counter() - parse_started

    # Запуск комітимо до decision-виклику: журнал пише з `run_id` окремою сесією (FK).
    # Позначка intake не дає воркеру забрати запуск, поки йде визначення профілю.
    with Session(engine) as s:
        book = get_or_create_book(s, path, title=title or _stem(file.filename))
        run = create_pipeline_run(s, book, cfg_default)
        run.claimed_by = INTAKE_CLAIM
        run.lease_until = datetime.now(UTC) + INTAKE_LEASE
        run_id, book_id = run.id, book.id
        s.commit()

    try:
        choice = _choose_profile(doc, profile, run_id, cfg_default, engine, factory)
        cfg = load_config(PROFILES[choice.value])
        est = estimate(doc, cfg)
        tracker = ProgressTracker(engine, run_id)

        if est.total_usd > cfg.limits.max_cost_usd:
            with Session(engine) as s:
                run = s.get(PipelineRun, run_id)
                assert run is not None
                run.status = "failed"
                run.claimed_by = None
                run.lease_until = None
                run.profile = choice.model_dump(mode="json")
                s.commit()
            tracker.run_status(
                "failed",
                RunError(step=None, code="cost_over_limit", message=MSG_COST, retryable=False),
            )
            raise ApiError(
                "cost_over_limit",
                MSG_COST,
                details={"estimate_usd": est.total_usd, "limit_usd": cfg.limits.max_cost_usd},
            )

        with Session(engine) as s:
            calibration = load_calibration(s, exclude=run_id)
        with Session(engine) as s:
            updated = s.execute(
                update(PipelineRun)
                .where(PipelineRun.id == run_id, PipelineRun.claimed_by == INTAKE_CLAIM)
                .values(
                    config=cfg.model_dump(mode="json"),
                    config_hash=config_hash(cfg),
                    profile=choice.model_dump(mode="json"),
                    expected_seconds=expected_seconds(
                        cfg,
                        est.chars,
                        required_steps(cfg),
                        parse_seconds=parse_seconds,
                        calibration=calibration,
                    ),
                    eta_inputs={
                        "pages": est.pages,
                        "chars": est.chars,
                        "parse_seconds": round(parse_seconds, 3),
                    },
                    claimed_by=None,
                    lease_until=None,
                )
            )
            s.commit()
        if updated.rowcount == 0:
            raise RuntimeError("оренда intake втрачена")
        tracker.run_status("pending")
        return CreateRunOut(
            run_id=run_id,
            book_id=book_id,
            estimate=est,
            profile=choice,
            progress=tracker.snapshot(),
        )
    except ApiError:
        raise
    except ProfileDetectionFailed:
        _fail_intake(engine, run_id, "profile_detection_failed", MSG_DETECT)
        raise ApiError(
            "profile_detection_failed",
            MSG_DETECT,
            status=503,
            details={"run_id": str(run_id)},
        ) from None
    except BaseException:
        _fail_intake(engine, run_id, "intake_failed", MSG_INTAKE)
        raise


def _stem(filename: str | None) -> str | None:
    return Path(filename).stem if filename else None


def _load_run(session: Session, run_id: UUID) -> PipelineRun:
    run = session.get(PipelineRun, run_id)
    if run is None:
        raise ApiError("run_not_found", "Запуск не знайдено.", status=404)
    return run


def _progress_of(session: Session, run: PipelineRun) -> RunProgress:
    stored: dict[str, Any] = run.progress or {}
    if stored:
        progress = RunProgress.model_validate(stored)
        progress.queue_position = queue_position(session, run.id)
        if progress.eta is not None and run.status == "pending":
            # Черга рухається між подіями: `starts_in` перераховуємо на момент запиту.
            progress.eta.starts_in = queue_wait_seconds(session, run)
        if progress.status != run.status:
            # Знімок міг відстати (збій між комітом статусу й трекером): істина — `run.status`.
            progress.status = run.status
            if run.status == "done":
                progress.steps_done = progress.step_count
                progress.active = []
                progress.batch = None
                progress.error = None
        return progress
    return RunProgress(
        run_id=run.id,
        seq=run.progress_seq,
        at=datetime.now(UTC),
        status=run.status,
        queue_position=queue_position(session, run.id),
    )


@router.get("/{run_id}", response_model=RunProgress)
def get_run(run_id: UUID, engine: Engine = Depends(get_engine)) -> RunProgress:
    with Session(engine) as s:
        return _progress_of(s, _load_run(s, run_id))


@router.post("/{run_id}/retry", response_model=RunProgress)
def retry_run(run_id: UUID, engine: Engine = Depends(get_engine)) -> RunProgress:
    with Session(engine) as s:
        run = _load_run(s, run_id)
        if run.status != "failed":
            raise ApiError(
                "run_not_failed",
                "Повторити можна лише запуск, що завершився помилкою.",
                status=409,
            )
        error = (run.progress or {}).get("error") or {}
        # Без профілю воркер запуск не візьме, а без явного `retryable: true` повтор не гарантований.
        if not run.profile or error.get("retryable") is not True:
            raise ApiError(
                "not_retryable",
                "Повтор цього запуску нічого не змінить.",
                status=409,
                details={"code": error.get("code")},
            )
        run.steps = {
            name: entry
            for name, entry in (run.steps or {}).items()
            if (entry or {}).get("status") != "failed"
        }
        run.status = "pending"
        run.claimed_by = None
        run.lease_until = None
        s.commit()
    # Знімок пишемо після коміту: збій коміту не стирає помилку `failed`-запуску.
    # Якщо запис знімка не вдався, `_progress_of` підставить актуальний `run.status`.
    try:
        ProgressTracker(engine, run_id).run_status("pending", None)
    except Exception as exc:
        log.error("Не вдалося записати знімок retry %s: %s", run_id, type(exc).__name__)
    with Session(engine) as s:
        return _progress_of(s, _load_run(s, run_id))
