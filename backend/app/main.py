from __future__ import annotations

import logging

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app import __version__
from app.api.v1.router import api_router
from app.core.config import Settings, get_settings
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging
from app.db.session import get_db
from app.middleware import (
    REQUEST_ID_HEADER,
    MetricsMiddleware,
    RateLimitMiddleware,
    RequestContextMiddleware,
)

logger = logging.getLogger("incident_tracker.app")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    app = FastAPI(
        title=settings.app_name,
        version=__version__,
        description="Incident tracking API: incidents, notes and (later) AI insights.",
    )

    # RequestContextMiddleware is added last so it wraps CORS and rate limiting
    # too: a 429 still gets a request ID, an echoed header and a log line.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=[REQUEST_ID_HEADER],
    )
    app.add_middleware(RateLimitMiddleware, settings=settings)
    logger.info(
        "rate limiter configured",
        extra={
            "event": "rate_limit_config",
            "window_seconds": settings.rate_limit_window_seconds,
            "write_requests": settings.rate_limit_write_requests,
            "insight_requests": settings.rate_limit_insight_requests,
            "trusted_proxy": settings.trusted_proxy,
            "trusted_proxy_hops": settings.trusted_proxy_hops,
            "debug": settings.rate_limit_debug,
        },
    )
    if settings.metrics_enabled:
        # Outside the rate limiter, so 429s are counted too.
        app.add_middleware(MetricsMiddleware)
    app.add_middleware(RequestContextMiddleware)

    register_exception_handlers(app)
    app.include_router(api_router, prefix=settings.api_prefix)

    if settings.metrics_enabled:
        from app.core import metrics

        @app.get("/metrics", tags=["system"], include_in_schema=False)
        def prometheus_metrics() -> Response:
            return Response(metrics.render(), media_type=metrics.CONTENT_TYPE)

    if settings.e2e_mode:
        if settings.environment.strip().lower() in {"production", "prod"}:
            raise RuntimeError("E2E_MODE must never be enabled when ENVIRONMENT is production")
        from app.api.e2e import router as e2e_router

        logger.warning("E2E_MODE is on: the test-only reset route is mounted")
        app.include_router(e2e_router, prefix=settings.api_prefix)

    #: "demo" means the offline mock provider is active, so the UI must say so
    #: instead of presenting canned text as an analysis.
    ai_mode = "demo" if settings.llm_provider.strip().lower() == "mock" else "live"

    # response_model=None: the annotation documents both outcomes without
    # FastAPI building a response model from it (same OpenAPI as before).
    @app.get(
        "/health",
        tags=["system"],
        summary="Liveness plus database probe",
        response_model=None,
    )
    def health(db: Session = Depends(get_db)) -> dict[str, object] | JSONResponse:
        try:
            db.execute(text("SELECT 1"))
        except SQLAlchemyError:
            logger.exception("health check database probe failed")
            return JSONResponse(
                status_code=503,
                content={
                    "status": "error",
                    "database": "unavailable",
                    "environment": settings.environment,
                    "version": __version__,
                    "ai_mode": ai_mode,
                    "llm_provider": settings.llm_provider,
                },
            )

        return {
            "status": "ok",
            "database": "ok",
            "environment": settings.environment,
            "version": __version__,
            "ai_mode": ai_mode,
            "llm_provider": settings.llm_provider,
        }

    return app


app = create_app()
