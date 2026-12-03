"""Уніфікована форма помилок API: {code, message, details}."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

log = logging.getLogger(__name__)


class ApiError(Exception):
    """Прикладна помилка з машинним кодом і повідомленням українською."""

    def __init__(
        self,
        code: str,
        message: str,
        status: int = 422,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = details or {}


def error_response(
    code: str, message: str, status: int, details: dict[str, Any] | None = None
) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"code": code, "message": message, "details": details or {}},
    )


async def _api_error_handler(_: Request, exc: ApiError) -> JSONResponse:
    return error_response(exc.code, exc.message, exc.status, exc.details)


async def _validation_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
    errors = [
        {
            "loc": [str(p) for p in e.get("loc", ())],
            "msg": e.get("msg", ""),
            "type": e.get("type", ""),
        }
        for e in exc.errors()
    ]
    return error_response("validation_error", "Некоректні дані запиту.", 422, {"errors": errors})


_HTTP_CODES = {
    404: ("not_found", "Ресурс не знайдено."),
    405: ("method_not_allowed", "Метод не дозволено."),
    400: ("bad_request", "Некоректний запит."),
    413: ("payload_too_large", "Файл завеликий."),
    415: ("unsupported_media_type", "Непідтримуваний тип вмісту."),
}


async def _http_handler(_: Request, exc: StarletteHTTPException) -> JSONResponse:
    code, message = _HTTP_CODES.get(exc.status_code, ("http_error", "Помилка запиту."))
    return error_response(code, message, exc.status_code)


async def _unhandled_handler(_: Request, exc: Exception) -> JSONResponse:
    log.error("Необроблена помилка запиту: %s", type(exc).__name__)
    return error_response("internal_error", "Внутрішня помилка сервісу.", 500)


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ApiError, _api_error_handler)  # type: ignore[arg-type]
    app.add_exception_handler(RequestValidationError, _validation_handler)  # type: ignore[arg-type]
    app.add_exception_handler(StarletteHTTPException, _http_handler)  # type: ignore[arg-type]
    app.add_exception_handler(Exception, _unhandled_handler)
