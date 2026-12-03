"""Фабрика FastAPI-застосунку."""

from __future__ import annotations

import json
from datetime import timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from fastapi import APIRouter, Depends, FastAPI
from sqlalchemy import Engine, func, select, text
from sqlalchemy.exc import SQLAlchemyError

from al import __version__
from al.api.book import router as book_router
from al.api.deps import ClientsFactory, get_engine, require_token
from al.api.errors import ApiError, install_error_handlers
from al.api.learner import router as learner_router
from al.api.quiz import router as quiz_router
from al.api.runs import router as runs_router
from al.db.models import KNOWLEDGE_SCHEMA, WorkerHeartbeat
from al.db.session import make_engine
from al.worker import heartbeat_alive_seconds

v1 = APIRouter(prefix="/v1", dependencies=[Depends(require_token)])


_SERVICE_DIR = Path(__file__).resolve().parents[3]


@lru_cache(maxsize=1)
def _head_revision() -> str | None:
    cfg = Config()
    cfg.set_main_option("script_location", str(_SERVICE_DIR / "migrations"))
    return ScriptDirectory.from_config(cfg).get_current_head()


@v1.get("/health")
def health(engine: Engine = Depends(get_engine)) -> dict[str, Any]:
    """Стан сервісу: БД, міграції (ревізія = head) і серце воркера."""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            current = MigrationContext.configure(
                conn, opts={"version_table_schema": KNOWLEDGE_SCHEMA}
            ).get_current_revision()
            beat_at, alive = conn.execute(
                select(
                    func.max(WorkerHeartbeat.beat_at),
                    func.coalesce(
                        func.max(WorkerHeartbeat.beat_at)
                        > func.now() - timedelta(seconds=heartbeat_alive_seconds()),
                        False,
                    ),
                )
            ).one()
    except SQLAlchemyError:
        raise ApiError(
            "unhealthy", "Сервіс тимчасово недоступний.", status=503, details={"db": False}
        ) from None
    return {
        "db": True,
        "migrations": current == _head_revision(),
        "worker": {"alive": bool(alive), "beat_at": beat_at.isoformat() if beat_at else None},
    }


v1.include_router(runs_router)
v1.include_router(book_router)
v1.include_router(learner_router)
v1.include_router(quiz_router)


def create_app(
    engine: Engine | None = None,
    *,
    clients_factory: ClientsFactory | None = None,
) -> FastAPI:
    """Створює застосунок; тести передають свій engine і фабрику фейкових клієнтів."""
    app = FastAPI(
        title="Adaptive Learning Knowledge API",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.engine = engine if engine is not None else make_engine()
    app.state.clients_factory = clients_factory
    install_error_handlers(app)
    app.include_router(v1)
    return app


def openapi_json(app: FastAPI) -> str:
    """Серіалізує OpenAPI-схему так, як її пише `al openapi` (ключі відсортовані)."""
    return json.dumps(app.openapi(), indent=2, ensure_ascii=False, sort_keys=True) + "\n"
