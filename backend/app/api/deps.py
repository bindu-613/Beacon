from __future__ import annotations

from functools import lru_cache

from fastapi import Query

from app.ai.base import LLMProvider
from app.ai.client import build_provider
from app.core.config import get_settings


class Pagination:
    """Shared limit/offset query parameters."""

    def __init__(
        self,
        limit: int = Query(default=25, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
    ) -> None:
        self.limit = limit
        self.offset = offset


@lru_cache
def get_provider() -> LLMProvider:
    """LLM provider for the configured settings (overridden in tests)."""
    try:
        return build_provider(get_settings())
    except Exception as exc:  # misconfiguration surfaces as a 503, not a crash
        from app.core.errors import AppError

        raise AppError(
            503,
            f"AI provider is not available: {exc}",
            code="llm_unavailable",
        ) from exc
