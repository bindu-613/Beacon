"""Per-client budgets protect the demo server; `/health` stays reachable."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.rate_limit import SlidingWindowLimiter
from app.db.session import get_db
from app.main import create_app

INCIDENT = {
    "title": "Checkout latency spike",
    "reporter": "dana.whitfield@support",
    "service": "core-api",
    "severity": "sev2",
}


@contextmanager
def limited_client(db_session: Session, **overrides: object) -> Iterator[TestClient]:
    """App with explicit budgets; other suites run with them switched off."""
    settings = Settings(
        **{
            "rate_limit_enabled": True,
            "rate_limit_window_seconds": 60,
            "rate_limit_requests": 10,
            "rate_limit_insight_requests": 5,
            **overrides,
        }
    )
    application = create_app(settings)
    application.dependency_overrides[get_db] = lambda: db_session
    with TestClient(application) as client:
        yield client
    application.dependency_overrides.clear()


def test_general_budget_answers_429_with_retry_after(db_session: Session) -> None:
    with limited_client(db_session, rate_limit_requests=2) as client:
        assert client.get("/api/v1/incidents").status_code == 200
        assert client.get("/api/v1/incidents").status_code == 200
        response = client.get("/api/v1/incidents")

    assert response.status_code == 429
    retry_after = int(response.headers["Retry-After"])
    assert 1 <= retry_after <= 60

    body = response.json()
    assert body["code"] == "rate_limited"
    assert "Too many requests" in body["detail"]
    # The request context still wraps the limiter, so the 429 is traceable.
    assert body["request_id"]
    assert response.headers["X-Request-ID"] == body["request_id"]


def test_insight_generation_has_its_own_tighter_budget(db_session: Session) -> None:
    with limited_client(
        db_session, rate_limit_requests=20, rate_limit_insight_requests=1
    ) as client:
        incident = client.post("/api/v1/incidents", json=INCIDENT).json()
        insights_url = f"/api/v1/incidents/{incident['id']}/insights"

        first = client.post(insights_url, json={"kind": "summary"})
        second = client.post(insights_url, json={"kind": "root_cause"})
        # Reading the incident is a different bucket, so it still works.
        still_served = client.get(f"/api/v1/incidents/{incident['id']}")

    assert first.status_code == 201
    assert second.status_code == 429
    assert second.json()["code"] == "rate_limited"
    assert "Retry-After" in second.headers
    assert still_served.status_code == 200


def test_budgets_are_tracked_per_client_ip(db_session: Session) -> None:
    first_client = {"X-Forwarded-For": "203.0.113.7"}
    # Last hop wins: a client cannot pick a fresh bucket by prepending a value.
    second_client = {"X-Forwarded-For": "198.51.100.9, 203.0.113.8"}

    with limited_client(db_session, rate_limit_requests=1) as client:
        assert client.get("/api/v1/incidents", headers=first_client).status_code == 200
        assert client.get("/api/v1/incidents", headers=first_client).status_code == 429
        neighbour = client.get("/api/v1/incidents", headers=second_client)

    assert neighbour.status_code == 200


def test_prepended_forwarded_header_cannot_escape_the_budget(db_session: Session) -> None:
    with limited_client(db_session, rate_limit_requests=1) as client:
        honest = client.get(
            "/api/v1/incidents", headers={"X-Forwarded-For": "198.51.100.9, 203.0.113.7"}
        )
        spoofed = client.get(
            "/api/v1/incidents", headers={"X-Forwarded-For": "9.9.9.9, 203.0.113.7"}
        )

    assert honest.status_code == 200
    assert spoofed.status_code == 429


def test_health_is_exempt_so_healthchecks_cannot_lock_themselves_out(
    db_session: Session,
) -> None:
    with limited_client(db_session, rate_limit_requests=1) as client:
        codes = [client.get("/health").status_code for _ in range(5)]

    assert codes == [200] * 5


def test_budgets_can_be_switched_off(db_session: Session) -> None:
    with limited_client(db_session, rate_limit_enabled=False, rate_limit_requests=1) as client:
        codes = [client.get("/api/v1/incidents").status_code for _ in range(4)]

    assert codes == [200] * 4


def test_sliding_window_frees_slots_once_the_window_passes() -> None:
    now = [1_000.0]
    limiter = SlidingWindowLimiter(window_seconds=60, clock=lambda: now[0])

    assert limiter.hit("api:203.0.113.7", 1).allowed
    denied = limiter.hit("api:203.0.113.7", 1)
    assert denied.allowed is False
    assert denied.retry_after == 60

    now[0] += 61
    assert limiter.hit("api:203.0.113.7", 1).allowed
