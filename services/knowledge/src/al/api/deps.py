"""Залежності FastAPI: engine, фабрика клієнтів, перевірка токена сервісу."""

from __future__ import annotations

import hmac
import os
from collections.abc import Callable
from uuid import UUID

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import Engine

from al.api.errors import ApiError
from al.config import RunConfig
from al.llm.base import Clients

ClientsFactory = Callable[[UUID, RunConfig], Clients]


def get_engine(request: Request) -> Engine:
    return request.app.state.engine


def get_clients_factory(request: Request) -> ClientsFactory | None:
    return request.app.state.clients_factory


_bearer = HTTPBearer(auto_error=False, description="Токен сервісу AL_SERVICE_TOKEN.")


def require_token(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> None:
    """Перевіряє `Authorization: Bearer <AL_SERVICE_TOKEN>` сталим за часом порівнянням."""
    expected = os.environ.get("AL_SERVICE_TOKEN", "")
    supplied = credentials.credentials if credentials is not None else ""
    ok = (
        bool(expected)
        and credentials is not None
        and hmac.compare_digest(supplied.encode(), expected.encode())
    )
    if not ok:
        raise ApiError("unauthorized", "Потрібен чинний токен сервісу.", status=401)
