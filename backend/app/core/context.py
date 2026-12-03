from __future__ import annotations

from contextvars import ContextVar

#: Request ID for the in-flight request, populated by RequestContextMiddleware.
request_id_ctx: ContextVar[str | None] = ContextVar("request_id", default=None)
