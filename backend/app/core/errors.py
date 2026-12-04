from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.context import request_id_ctx

logger = logging.getLogger("incident_tracker.errors")

_DEFAULT_CODES: dict[int, str] = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    422: "validation_error",
    429: "rate_limited",
    500: "internal_error",
    503: "service_unavailable",
}


class AppError(StarletteHTTPException):
    """HTTP error carrying a stable machine-readable ``code``."""

    def __init__(self, status_code: int, detail: str, code: str | None = None) -> None:
        super().__init__(status_code=status_code, detail=detail)
        self.code = code or _DEFAULT_CODES.get(status_code, "error")


def error_body(detail: object, code: str) -> dict[str, object]:
    return {
        "detail": detail,
        "code": code,
        "request_id": request_id_ctx.get(),
    }


def _validation_errors(exc: RequestValidationError) -> list[dict[str, object]]:
    return [
        {
            "type": error.get("type"),
            "loc": [str(part) for part in error.get("loc", ())],
            "msg": error.get("msg"),
        }
        for error in exc.errors()
    ]


def _constraint_name(exc: IntegrityError) -> str | None:
    """Best-effort constraint name for the log line (never the values)."""
    original = getattr(exc, "orig", None)
    name = getattr(original, "diag", None)
    return getattr(name, "constraint_name", None) if name is not None else None


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        code = getattr(exc, "code", None) or _DEFAULT_CODES.get(exc.status_code, "error")
        return JSONResponse(
            status_code=exc.status_code,
            content=error_body(exc.detail, code),
            headers=getattr(exc, "headers", None),
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content=error_body(_validation_errors(exc), "validation_error"),
        )

    @app.exception_handler(IntegrityError)
    async def handle_integrity_error(
        request: Request, exc: IntegrityError
    ) -> JSONResponse:
        """A constraint violation is a client conflict, never a 500."""
        logger.warning(
            "write rejected by a database constraint",
            extra={
                "event": "integrity_error",
                "method": request.method,
                "path": request.url.path,
                "constraint": _constraint_name(exc),
            },
        )
        return JSONResponse(
            status_code=409,
            content=error_body(
                "The request conflicts with an existing record or a database constraint",
                "conflict",
            ),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        logger.exception(
            "unhandled error while processing request",
            extra={
                "event": "unhandled_error",
                "method": request.method,
                "path": request.url.path,
            },
        )
        return JSONResponse(
            status_code=500,
            content=error_body("Internal server error", "internal_error"),
        )
