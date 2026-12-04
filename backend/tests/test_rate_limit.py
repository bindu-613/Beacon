"""Per-client write budgets: insight generation and every other write."""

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
    """App with explicit budgets; other suites run with both buckets off."""
    settings = Settings(
        **{
            "rate_limit_window_seconds": 60,
            "rate_limit_insight_requests": 10,
            "rate_limit_write_requests": 60,
            "trusted_proxy": True,
            **overrides,
        }
    )
    application = create_app(settings)
    application.dependency_overrides[get_db] = lambda: db_session
    with TestClient(application) as client:
        yield client
    application.dependency_overrides.clear()


def test_writes_under_the_limit_pass(db_session: Session) -> None:
    with limited_client(db_session, rate_limit_write_requests=3) as client:
        codes = [client.post("/api/v1/incidents", json=INCIDENT).status_code for _ in range(3)]

    assert codes == [201, 201, 201]


def test_writes_over_the_limit_return_429_with_retry_after(db_session: Session) -> None:
    with limited_client(db_session, rate_limit_write_requests=2) as client:
        for _ in range(2):
            assert client.post("/api/v1/incidents", json=INCIDENT).status_code == 201
        response = client.post("/api/v1/incidents", json=INCIDENT)
        read_after = client.get("/api/v1/incidents")

    assert response.status_code == 429
    retry_after = int(response.headers["Retry-After"])
    assert 1 <= retry_after <= 60

    body = response.json()
    assert body["code"] == "rate_limited"
    assert body["request_id"]
    assert response.headers["X-Request-ID"] == body["request_id"]

    # Reads are not budgeted, so the UI can still show what exists.
    assert read_after.status_code == 200


def test_insight_generation_has_its_own_budget(db_session: Session) -> None:
    with limited_client(
        db_session, rate_limit_write_requests=20, rate_limit_insight_requests=1
    ) as client:
        incident = client.post("/api/v1/incidents", json=INCIDENT).json()
        url = f"/api/v1/incidents/{incident['id']}/insights"

        first = client.post(url, json={"kind": "summary"})
        second = client.post(url, json={"kind": "root_cause"})
        other_write = client.patch(
            f"/api/v1/incidents/{incident['id']}", json={"severity": "sev1"}
        )

    assert first.status_code == 201
    assert second.status_code == 429
    assert second.json()["code"] == "rate_limited"
    # A separate bucket: the insight budget being spent does not block writes.
    assert other_write.status_code == 200


def test_a_zero_limit_disables_that_bucket(db_session: Session) -> None:
    with limited_client(
        db_session, rate_limit_write_requests=0, rate_limit_insight_requests=0
    ) as client:
        writes = [client.post("/api/v1/incidents", json=INCIDENT).status_code for _ in range(5)]

    assert writes == [201] * 5


def test_health_and_reads_are_never_budgeted(db_session: Session) -> None:
    with limited_client(db_session, rate_limit_write_requests=1) as client:
        health = [client.get("/health").status_code for _ in range(5)]
        reads = [client.get("/api/v1/incidents").status_code for _ in range(5)]

    assert health == [200] * 5
    assert reads == [200] * 5


def test_budgets_are_tracked_per_client_ip(db_session: Session) -> None:
    first_client = {"X-Forwarded-For": "203.0.113.7"}
    second_client = {"X-Forwarded-For": "198.51.100.9, 203.0.113.8"}

    with limited_client(db_session, rate_limit_write_requests=1) as client:
        assert client.post("/api/v1/incidents", json=INCIDENT, headers=first_client).status_code == 201
        assert client.post("/api/v1/incidents", json=INCIDENT, headers=first_client).status_code == 429
        neighbour = client.post("/api/v1/incidents", json=INCIDENT, headers=second_client)

    assert neighbour.status_code == 201


def test_forwarded_header_is_ignored_without_a_trusted_proxy(db_session: Session) -> None:
    with limited_client(
        db_session, trusted_proxy=False, rate_limit_write_requests=1
    ) as client:
        first = client.post(
            "/api/v1/incidents", json=INCIDENT, headers={"X-Forwarded-For": "203.0.113.7"}
        )
        second = client.post(
            "/api/v1/incidents", json=INCIDENT, headers={"X-Forwarded-For": "9.9.9.9"}
        )

    assert first.status_code == 201
    assert second.status_code == 429, "an untrusted header must not create a new bucket"


def test_prepended_forwarded_header_cannot_escape_the_budget(db_session: Session) -> None:
    with limited_client(db_session, rate_limit_write_requests=1) as client:
        honest = client.post(
            "/api/v1/incidents",
            json=INCIDENT,
            headers={"X-Forwarded-For": "198.51.100.9, 203.0.113.7"},
        )
        spoofed = client.post(
            "/api/v1/incidents",
            json=INCIDENT,
            headers={"X-Forwarded-For": "9.9.9.9, 203.0.113.7"},
        )

    assert honest.status_code == 201
    assert spoofed.status_code == 429


def test_counters_are_isolated_between_apps(db_session: Session) -> None:
    """A fresh app (as each test gets) starts from an empty budget."""
    with limited_client(db_session, rate_limit_write_requests=1) as first_app:
        assert first_app.post("/api/v1/incidents", json=INCIDENT).status_code == 201
        assert first_app.post("/api/v1/incidents", json=INCIDENT).status_code == 429

    with limited_client(db_session, rate_limit_write_requests=1) as second_app:
        assert second_app.post("/api/v1/incidents", json=INCIDENT).status_code == 201


def test_sliding_window_resets_after_it_expires() -> None:
    now = [1_000.0]
    limiter = SlidingWindowLimiter(window_seconds=60, clock=lambda: now[0])

    assert limiter.hit("write:203.0.113.7", 1).allowed
    denied = limiter.hit("write:203.0.113.7", 1)
    assert denied.allowed is False
    assert denied.retry_after == 60

    now[0] += 61
    assert limiter.hit("write:203.0.113.7", 1).allowed
