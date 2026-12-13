from __future__ import annotations

import logging
import re
import secrets
import time
import uuid

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp

from app.core import metrics
from app.core.config import Settings
from app.core.context import request_id_ctx
from app.core.errors import error_body
from app.core.rate_limit import (
    ClientAddress,
    SlidingWindowLimiter,
    mask_address,
    mask_forwarded_for,
    resolve_client_address,
)

logger = logging.getLogger("incident_tracker.http")

REQUEST_ID_HEADER = "X-Request-ID"


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Assigns a request ID and emits exactly one structured log line per request."""

    def __init__(self, app: ASGIApp, header_name: str = REQUEST_ID_HEADER) -> None:
        super().__init__(app)
        self.header_name = header_name

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        request_id = request.headers.get(self.header_name) or str(uuid.uuid4())
        token = request_id_ctx.set(request_id)
        started = time.perf_counter()

        try:
            response = await call_next(request)
        except Exception:
            logger.exception(
                "request failed",
                extra={
                    "event": "http_request",
                    "request_id": request_id,
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": 500,
                    "latency_ms": round((time.perf_counter() - started) * 1000, 2),
                },
            )
            raise
        else:
            response.headers[self.header_name] = request_id
            logger.info(
                "request completed",
                extra={
                    "event": "http_request",
                    "request_id": request_id,
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": response.status_code,
                    "latency_ms": round((time.perf_counter() - started) * 1000, 2),
                    "client_ip": request.client.host if request.client else None,
                },
            )
            return response
        finally:
            request_id_ctx.reset(token)


class MetricsMiddleware(BaseHTTPMiddleware):
    """Counts and times every request by method, route template and status.

    The route label is the matched route's template (``/api/v1/incidents/
    {incident_id}``), found by matching the request against the app's routes,
    so IDs never become label values. Anything that matches no route is
    labelled ``<unmatched>``.
    """

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        started = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            metrics.observe_http(
                request.method,
                metrics.RATE_LIMITED_ROUTE if status == 429 else _route_template(request),
                status,
                time.perf_counter() - started,
            )


def _route_template(request: Request) -> str:
    """The request path with every path parameter replaced by ``{name}``.

    FastAPI records the matched route in the scope; a request that matched
    nothing has no route there. Rebuilding the template from the real path
    keeps the full prefix (the stored route path omits an include prefix)
    while making sure no ID ever reaches a label.
    """
    if request.scope.get("route") is None:
        return metrics.UNMATCHED_ROUTE
    by_value = {str(value): name for name, value in request.path_params.items()}
    segments = request.url.path.split("/")
    return "/".join(f"{{{by_value[seg]}}}" if seg in by_value else seg for seg in segments)


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Per-client-IP budgets for writes, so one client cannot dominate the demo.

    Two buckets: insight generation (the slowest request) and every other write.
    Reads and ``/health`` are unlimited, so the UI stays usable and a container
    healthcheck can never lock itself out. A bucket whose limit is ``0`` is off.

    The counters live in this process, so each worker keeps its own; running
    several workers needs a shared store (Redis) or a gateway-level limiter.
    """

    _WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        super().__init__(app)
        self._insight_limit = settings.rate_limit_insight_requests
        self._write_limit = settings.rate_limit_write_requests
        self._trusted_proxy = settings.trusted_proxy
        self._hops = settings.trusted_proxy_hops
        self._debug = settings.rate_limit_debug
        # Per-process salt for masked addresses in the debug line; never logged.
        self._mask_salt = secrets.token_bytes(16)
        self._insight_path = re.compile(
            rf"^{re.escape(settings.api_prefix)}/incidents/[^/]+/insights/?$"
        )
        self.limiter = SlidingWindowLimiter(
            window_seconds=settings.rate_limit_window_seconds
        )

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        bucket, limit = self._bucket(request)
        if self._debug and bucket != "read":
            self._log_debug(request, bucket, limit)
        if limit <= 0:
            return await call_next(request)

        client = self._client_address(request).address
        decision = self.limiter.hit(f"{bucket}:{client}", limit)

        if not decision.allowed:
            metrics.RATE_LIMIT_REJECTIONS.labels(bucket).inc()
            logger.warning(
                "request rate limited",
                extra={
                    "event": "rate_limited",
                    "bucket": bucket,
                    "client_ip": client,
                    "limit": limit,
                    "retry_after_seconds": decision.retry_after,
                    "method": request.method,
                    "path": request.url.path,
                },
            )
            return JSONResponse(
                status_code=429,
                content=error_body(
                    "Too many requests. This demo limits how often one client can write; "
                    f"try again in {decision.retry_after} seconds.",
                    "rate_limited",
                ),
                headers={"Retry-After": str(decision.retry_after)},
            )

        return await call_next(request)

    def _bucket(self, request: Request) -> tuple[str, int]:
        if request.method == "POST" and self._insight_path.match(request.url.path):
            return "insight", self._insight_limit
        if request.method in self._WRITE_METHODS:
            return "write", self._write_limit
        return "read", 0

    def _log_debug(self, request: Request, bucket: str, limit: int) -> None:
        """RATE_LIMIT_DEBUG only: how this request's budget key was chosen."""
        resolved = self._client_address(request)
        forwarded = request.headers.get("x-forwarded-for")
        logger.info(
            "rate limit key resolved",
            extra={
                "event": "rate_limit_debug",
                "bucket": bucket,
                "limit": limit,
                "client_key": mask_address(resolved.address, self._mask_salt),
                "key_source": resolved.source,
                "trusted_proxy": self._trusted_proxy,
                "trusted_proxy_hops": self._hops,
                "xff_entries": len(forwarded.split(",")) if forwarded else 0,
                "xff_masked": mask_forwarded_for(forwarded, self._mask_salt),
                "peer_masked": mask_address(
                    request.client.host if request.client else None, self._mask_salt
                ),
                "method": request.method,
                "path": request.url.path,
            },
        )

    def _client_address(self, request: Request) -> ClientAddress:
        return resolve_client_address(
            request.headers.get("x-forwarded-for"),
            request.client.host if request.client else None,
            trusted_proxy=self._trusted_proxy,
            hops=self._hops,
        )
