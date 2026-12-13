"""/metrics: off by default, Prometheus text when on, low-cardinality labels."""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.ai.client import MockProvider
from app.api.deps import get_provider
from app.core import metrics
from app.core.config import Settings
from app.db.session import get_db
from app.main import create_app

INCIDENT = {"title": "Checkout latency spike", "reporter": "dana"}


def sample(name: str, **labels: str) -> float:
    return metrics.REGISTRY.get_sample_value(name, labels) or 0.0


@pytest.fixture()
def metrics_client(db_session: Session) -> Iterator[TestClient]:
    settings = Settings(
        metrics_enabled=True, rate_limit_write_requests=0, rate_limit_insight_requests=0
    )
    application = create_app(settings)
    application.dependency_overrides[get_db] = lambda: db_session
    application.dependency_overrides[get_provider] = lambda: MockProvider()
    with TestClient(application) as client:
        yield client


def test_metrics_endpoint_is_absent_by_default(client: TestClient) -> None:
    assert Settings().metrics_enabled is False
    assert client.get("/metrics").status_code == 404


def test_render_keeps_metrics_off() -> None:
    import re
    from pathlib import Path

    render = (Path(__file__).resolve().parents[2] / "render.yaml").read_text(encoding="utf-8")
    match = re.search(r'key: METRICS_ENABLED\s+value: "(\w+)"', render)
    assert match is None or match.group(1) == "false"


def test_metrics_are_prometheus_text(metrics_client: TestClient) -> None:
    response = metrics_client.get("/metrics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain; version=")
    assert "# TYPE beacon_http_requests_total counter" in response.text
    assert "# TYPE beacon_http_request_duration_seconds histogram" in response.text


def test_requests_are_labelled_by_route_template_not_id(metrics_client: TestClient) -> None:
    route = "/api/v1/incidents/{incident_id}"
    before = sample("beacon_http_requests_total", method="GET", route=route, status="200")
    incident_id = metrics_client.post("/api/v1/incidents", json=INCIDENT).json()["id"]

    metrics_client.get(f"/api/v1/incidents/{incident_id}")
    metrics_client.get(f"/api/v1/incidents/{uuid.uuid4()}")  # 404 under the same template

    after = sample("beacon_http_requests_total", method="GET", route=route, status="200")
    assert after - before == 1
    assert sample("beacon_http_requests_total", method="GET", route=route, status="404") >= 1
    assert incident_id not in metrics_client.get("/metrics").text
    assert (
        sample("beacon_http_request_duration_seconds_count", method="GET", route=route, status="200")
        >= 1
    )


def test_unknown_paths_share_one_label(metrics_client: TestClient) -> None:
    before = sample(
        "beacon_http_requests_total", method="GET", route=metrics.UNMATCHED_ROUTE, status="404"
    )
    for path in ("/wp-admin", "/.env", f"/random/{uuid.uuid4()}"):
        assert metrics_client.get(path).status_code == 404
    after = sample(
        "beacon_http_requests_total", method="GET", route=metrics.UNMATCHED_ROUTE, status="404"
    )
    assert after - before == 3
    assert "wp-admin" not in metrics_client.get("/metrics").text


def test_wrong_method_keeps_the_route_template(metrics_client: TestClient) -> None:
    response = metrics_client.put("/api/v1/incidents")
    assert response.status_code == 405
    assert sample("beacon_http_requests_total", method="PUT", route="/api/v1/incidents", status="405") >= 1


def test_llm_calls_tokens_and_attempts_are_counted(metrics_client: TestClient) -> None:
    labels = {"provider": "mock", "kind": "summary"}
    calls_before = sample("beacon_llm_calls_total", outcome="success", **labels)
    attempts_before = sample("beacon_llm_attempts_total", **labels)
    tokens_before = sample(
        "beacon_llm_tokens_total", direction="input", estimated="true", **labels
    )

    incident_id = metrics_client.post("/api/v1/incidents", json=INCIDENT).json()["id"]
    response = metrics_client.post(
        f"/api/v1/incidents/{incident_id}/insights", json={"kind": "summary"}
    )
    assert response.status_code == 201

    assert sample("beacon_llm_calls_total", outcome="success", **labels) - calls_before == 1
    assert sample("beacon_llm_attempts_total", **labels) - attempts_before == 1
    # The mock's counts are estimates, and the label says so.
    assert (
        sample("beacon_llm_tokens_total", direction="input", estimated="true", **labels)
        > tokens_before
    )
    assert sample("beacon_llm_call_duration_seconds_count", **labels) >= 1


def test_rate_limit_rejections_are_counted(db_session: Session) -> None:
    settings = Settings(metrics_enabled=True, rate_limit_write_requests=1)
    application = create_app(settings)
    application.dependency_overrides[get_db] = lambda: db_session
    before = sample("beacon_rate_limit_rejections_total", bucket="write")
    with TestClient(application) as client:
        client.post("/api/v1/incidents", json=INCIDENT)
        assert client.post("/api/v1/incidents", json=INCIDENT).status_code == 429
        # Refused before routing, so it gets its own label rather than a template.
        route = metrics.RATE_LIMITED_ROUTE
        assert sample("beacon_http_requests_total", method="POST", route=route, status="429") >= 1
    assert sample("beacon_rate_limit_rejections_total", bucket="write") - before == 1


def test_database_queries_are_timed_by_verb(engine: Engine) -> None:
    metrics.instrument_engine(engine)
    metrics.instrument_engine(engine)  # idempotent: one observation per query
    before = sample("beacon_db_query_duration_seconds_count", operation="select")
    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))
    assert sample("beacon_db_query_duration_seconds_count", operation="select") - before == 1


@pytest.mark.parametrize(
    ("statement", "verb"),
    [
        ("SELECT * FROM incidents", "select"),
        ("  insert into notes values (1)", "insert"),
        ("UPDATE incidents SET x = 1", "update"),
        ("DELETE FROM ai_insights", "delete"),
        ("PRAGMA foreign_keys=ON", "other"),
        ("", "other"),
    ],
)
def test_sql_operation_is_only_the_verb(statement: str, verb: str) -> None:
    assert metrics.sql_operation(statement) == verb
