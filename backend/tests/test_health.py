from __future__ import annotations

from fastapi.testclient import TestClient


def test_health_reports_database_ok(client: TestClient) -> None:
    response = client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["database"] == "ok"
    assert body["version"]


def test_health_reports_demo_mode_for_the_offline_provider(client: TestClient) -> None:
    body = client.get("/health").json()

    assert body["ai_mode"] == "demo"
    assert body["llm_provider"] == "mock"


def test_request_id_header_is_echoed(client: TestClient) -> None:
    response = client.get("/health", headers={"X-Request-ID": "req-abc-123"})

    assert response.headers["X-Request-ID"] == "req-abc-123"


def test_request_id_is_generated_when_missing(client: TestClient) -> None:
    response = client.get("/health")

    assert len(response.headers["X-Request-ID"]) == 36


def test_error_body_carries_code_and_request_id(client: TestClient) -> None:
    response = client.get("/api/v1/incidents/2f0b3a44-4a92-4c93-9a3f-1f3f4b0d0f11")

    assert response.status_code == 404
    body = response.json()
    assert body["code"] == "incident_not_found"
    assert body["request_id"] == response.headers["X-Request-ID"]


def test_unknown_route_uses_error_body(client: TestClient) -> None:
    response = client.get("/api/v1/does-not-exist")

    assert response.status_code == 404
    assert response.json()["code"] == "not_found"
