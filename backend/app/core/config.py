from __future__ import annotations

from functools import lru_cache

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

#: Passwords that ship with local/compose defaults. A public deployment must not
#: accept any of them.
_WEAK_DATABASE_PASSWORDS = frozenset(
    {"", "incident", "postgres", "password", "changeme", "secret"}
)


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

    #: Expose Prometheus metrics at /metrics and time HTTP requests and database
    #: queries. Off by default and on Render; turned on for local load tests.
    metrics_enabled: bool = False

    #: Mounts the test-only reset route used by the Playwright suite. Never set
    #: in docker-compose.prod.yml or render.yaml; refused when ENVIRONMENT is
    #: production.
    e2e_mode: bool = False

    # --- Rate limiting ------------------------------------------------------
    # Protects the demo server from one client dominating it. In-memory and
    # per-process: enough for a single API container, not a distributed quota.
    # A limit of 0 disables that bucket.
    rate_limit_window_seconds: int = 60
    #: Insight generation, the slowest write.
    rate_limit_insight_requests: int = 10
    #: Every other write (POST/PUT/PATCH/DELETE).
    rate_limit_write_requests: int = 60
    #: Only honour X-Forwarded-For when the API sits behind a proxy that sets it.
    trusted_proxy: bool = False
    #: Extra trusted proxies between the client and the proxy nearest the API.
    #: 0 uses the last X-Forwarded-For entry; each hop steps one entry left.
    #: The leftmost (client-written) entries are never trusted beyond that.
    trusted_proxy_hops: int = Field(default=0, ge=0, le=10)
    #: Diagnostic: log the resolved client key and X-Forwarded-For (masked: a
    #: coarse prefix and a salted hash, never a full address) for every budgeted
    #: request. Off by default; turn it on briefly to check a proxy chain.
    rate_limit_debug: bool = False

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

    @model_validator(mode="after")
    def _refuse_development_database_password(self) -> Settings:
        """Fail fast instead of serving a public demo on a guessable database.

        Only enforced when ``ENVIRONMENT=production``, so local runs and tests
        keep their zero-config defaults.
        """
        if self.environment.strip().lower() not in {"production", "prod"}:
            return self

        # Render (and other free tiers) run on SQLite, which has no password to
        # guard. The weak-password check only applies to network databases.
        if not self.database_url.strip().lower().startswith(("postgresql", "postgres")):
            return self

        try:
            password = make_url(self.database_url).password
        except ArgumentError as exc:
            raise ValueError(
                "DATABASE_URL could not be parsed; expected something like "
                "postgresql+psycopg://user:password@db:5432/incident_tracker"
            ) from exc

        if password is None or password.strip().lower() in _WEAK_DATABASE_PASSWORDS:
            raise ValueError(
                "ENVIRONMENT=production refuses the development database password. "
                "Set POSTGRES_PASSWORD in the production .env to a long random value "
                "(for example `openssl rand -hex 24`), then restart the stack."
            )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
