from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration, read from the environment (and an optional .env file)."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "Incident Tracker API"
    environment: str = "local"
    api_prefix: str = "/api/v1"

    database_url: str = "sqlite:///./incident_tracker.db"
    sql_echo: bool = False

    cors_origins: list[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]

    log_level: str = "INFO"

    # --- Rate limiting ------------------------------------------------------
    # Protects the demo server from one client dominating it. In-memory and
    # per-process: enough for a single API container, not a distributed quota.
    rate_limit_enabled: bool = True
    rate_limit_window_seconds: int = 60
    #: Requests per window, per client IP, across the API.
    rate_limit_requests: int = 120
    #: Tighter budget for insight generation (the slowest endpoint).
    rate_limit_insight_requests: int = 5
    #: Behind nginx the TCP peer is the proxy, so the client IP comes from
    #: X-Forwarded-For. Turn this off if the API is reachable directly.
    rate_limit_trust_forwarded_for: bool = True

    # --- AI insights -----------------------------------------------------
    # "mock" works offline; set LLM_PROVIDER=anthropic|openai|bedrock for a real model.
    llm_provider: str = "mock"
    llm_model: str | None = None
    llm_api_key: str | None = None
    llm_base_url: str | None = None
    anthropic_api_key: str | None = None
    openai_api_key: str | None = None
    aws_region: str = "us-east-1"
    llm_timeout_seconds: float = 20.0
    #: One retry on timeouts/5xx/invalid payloads.
    llm_max_retries: int = 1
    llm_max_output_tokens: int = 1024
    llm_max_notes: int = 20
    llm_max_note_chars: int = 1200
    llm_max_context_chars: int = 8000


@lru_cache
def get_settings() -> Settings:
    return Settings()
