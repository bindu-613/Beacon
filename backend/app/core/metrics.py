"""Prometheus metrics for the API, the LLM layer, the rate limiter and the database.

All metrics live in one module-level registry, so creating several apps in one
process (as the tests do) never registers a metric twice. Labels are kept to
small, fixed sets: route *templates* such as ``/api/v1/incidents/{incident_id}``
(never raw paths or IDs), HTTP methods and status codes, provider names,
insight kinds, bucket names and SQL verbs.

The counters are process-local: with several uvicorn workers each would report
its own numbers. The demo runs one worker.
"""

from __future__ import annotations

import time
from typing import Any

from prometheus_client import CONTENT_TYPE_LATEST as CONTENT_TYPE
from prometheus_client import CollectorRegistry, Counter, Histogram, generate_latest
from sqlalchemy import Engine, event

REGISTRY = CollectorRegistry(auto_describe=True)

#: Routes that did not match anything share one label, so a scanner probing
#: random URLs cannot create a label value per path.
UNMATCHED_ROUTE = "<unmatched>"
#: A 429 is answered before routing; beacon_rate_limit_rejections_total has the bucket.
RATE_LIMITED_ROUTE = "<rate_limited>"

_LATENCY_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)
_DB_BUCKETS = (0.0005, 0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0)

HTTP_REQUESTS = Counter(
    "beacon_http_requests_total",
    "HTTP requests by method, route template and status code.",
    ["method", "route", "status"],
    registry=REGISTRY,
)
HTTP_LATENCY = Histogram(
    "beacon_http_request_duration_seconds",
    "HTTP request latency by method, route template and status code.",
    ["method", "route", "status"],
    buckets=_LATENCY_BUCKETS,
    registry=REGISTRY,
)

LLM_CALLS = Counter(
    "beacon_llm_calls_total",
    "LLM calls (one per insight generation, retries included) by outcome.",
    ["provider", "kind", "outcome"],
    registry=REGISTRY,
)
LLM_LATENCY = Histogram(
    "beacon_llm_call_duration_seconds",
    "Wall time of one LLM call including retries.",
    ["provider", "kind"],
    buckets=_LATENCY_BUCKETS,
    registry=REGISTRY,
)
LLM_ATTEMPTS = Counter(
    "beacon_llm_attempts_total",
    "Provider attempts; more than one per call means retries happened.",
    ["provider", "kind"],
    registry=REGISTRY,
)
LLM_TOKENS = Counter(
    "beacon_llm_tokens_total",
    "Tokens reported for successful calls. estimated=true means the provider "
    "did not count them (the offline mock divides characters by four).",
    ["provider", "kind", "direction", "estimated"],
    registry=REGISTRY,
)

RATE_LIMIT_REJECTIONS = Counter(
    "beacon_rate_limit_rejections_total",
    "Requests refused with 429, by budget bucket.",
    ["bucket"],
    registry=REGISTRY,
)

DB_QUERY_LATENCY = Histogram(
    "beacon_db_query_duration_seconds",
    "Time spent in database cursor execution, by SQL verb.",
    ["operation"],
    buckets=_DB_BUCKETS,
    registry=REGISTRY,
)

_SQL_VERBS = frozenset({"select", "insert", "update", "delete"})


def render() -> bytes:
    """The registry in Prometheus text exposition format."""
    return generate_latest(REGISTRY)


def observe_http(method: str, route: str, status: int, seconds: float) -> None:
    labels = (method, route, str(status))
    HTTP_REQUESTS.labels(*labels).inc()
    HTTP_LATENCY.labels(*labels).observe(seconds)


def observe_llm_call(
    *,
    provider: str,
    kind: str,
    success: bool,
    attempts: int,
    seconds: float,
    input_tokens: int | None,
    output_tokens: int | None,
    tokens_estimated: bool,
) -> None:
    LLM_CALLS.labels(provider, kind, "success" if success else "failure").inc()
    LLM_LATENCY.labels(provider, kind).observe(seconds)
    LLM_ATTEMPTS.labels(provider, kind).inc(attempts)
    estimated = "true" if tokens_estimated else "false"
    if input_tokens:
        LLM_TOKENS.labels(provider, kind, "input", estimated).inc(input_tokens)
    if output_tokens:
        LLM_TOKENS.labels(provider, kind, "output", estimated).inc(output_tokens)


def sql_operation(statement: str) -> str:
    """The SQL verb of a statement, or ``other`` (never the statement itself)."""
    verb = statement.lstrip().split(None, 1)[0].lower() if statement.strip() else ""
    return verb if verb in _SQL_VERBS else "other"


_INSTRUMENTED_ENGINES: set[int] = set()


def instrument_engine(engine: Engine) -> None:
    """Time every cursor execution on ``engine`` (idempotent per engine)."""
    if id(engine) in _INSTRUMENTED_ENGINES:
        return
    _INSTRUMENTED_ENGINES.add(id(engine))

    @event.listens_for(engine, "before_cursor_execute")
    def _start(conn: Any, cursor: Any, statement: str, *args: Any) -> None:
        conn.info.setdefault("beacon_query_start", []).append(time.perf_counter())

    @event.listens_for(engine, "after_cursor_execute")
    def _stop(conn: Any, cursor: Any, statement: str, *args: Any) -> None:
        starts = conn.info.get("beacon_query_start")
        if starts:
            DB_QUERY_LATENCY.labels(sql_operation(statement)).observe(
                time.perf_counter() - starts.pop()
            )


__all__ = [
    "CONTENT_TYPE",
    "REGISTRY",
    "UNMATCHED_ROUTE",
    "instrument_engine",
    "observe_http",
    "observe_llm_call",
    "render",
    "sql_operation",
]
