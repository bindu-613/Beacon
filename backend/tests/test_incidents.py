from __future__ import annotations

import uuid
from collections.abc import Callable

from fastapi.testclient import TestClient


def test_create_incident_applies_defaults(client: TestClient) -> None:
    response = client.post(
        "/api/v1/incidents",
        json={"title": "Workflow stuck in queued state", "reporter": "ana"},
    )

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "open"
    assert body["severity"] == "sev3"
    assert body["resolved_at"] is None
    assert body["assignee"] is None
    uuid.UUID(body["id"])
    assert body["started_at"].endswith("Z")
    assert body["created_at"].endswith("Z")


def test_create_incident_rejects_invalid_severity(client: TestClient) -> None:
    response = client.post(
        "/api/v1/incidents",
        json={"title": "Bad severity", "reporter": "ana", "severity": "sev9"},
    )

    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"


def test_list_incidents_filters_and_paginates(
    client: TestClient, make_incident: Callable[..., dict]
) -> None:
    make_incident(
        title="SQL timeout on nightly report",
        severity="sev1",
        service="reporting-api",
        status="in_progress",
    )
    make_incident(title="Salesforce sync 401", service="salesforce-sync")

    by_severity = client.get("/api/v1/incidents", params={"severity": "sev1"}).json()
    assert by_severity["total"] == 1
    assert by_severity["items"][0]["title"] == "SQL timeout on nightly report"

    by_status = client.get("/api/v1/incidents", params={"status": "open"}).json()
    assert by_status["total"] == 1

    by_service = client.get(
        "/api/v1/incidents", params={"service": "salesforce-sync"}
    ).json()
    assert by_service["total"] == 1

    page = client.get("/api/v1/incidents", params={"limit": 1, "offset": 0}).json()
    assert page["total"] == 2
    assert page["limit"] == 1
    assert len(page["items"]) == 1
    assert page["offset"] == 0


def test_list_incidents_searches_title_and_description(
    client: TestClient, make_incident: Callable[..., dict]
) -> None:
    make_incident(
        title="Payment webhook retries exhausting the queue",
        description="Upstream returns 502 for card tokens",
    )
    make_incident(title="Dashboard slow for large tenants")

    assert client.get("/api/v1/incidents", params={"q": "webhook"}).json()["total"] == 1
    assert client.get("/api/v1/incidents", params={"q": "502"}).json()["total"] == 1
    assert client.get("/api/v1/incidents", params={"q": "nothing-here"}).json()["total"] == 0


def test_list_incidents_sorts_by_severity(
    client: TestClient, make_incident: Callable[..., dict]
) -> None:
    make_incident(title="Low priority cleanup", severity="sev4")
    make_incident(title="Total outage", severity="sev1")

    ascending = client.get(
        "/api/v1/incidents", params={"sort": "severity", "order": "asc"}
    ).json()
    assert [item["severity"] for item in ascending["items"]] == ["sev1", "sev4"]


def test_stats_route_is_not_shadowed_by_incident_id(
    client: TestClient, make_incident: Callable[..., dict]
) -> None:
    make_incident()
    make_incident(status="resolved")

    response = client.get("/api/v1/incidents/stats")

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 2
    assert body["by_status"]["open"] == 1
    assert body["by_status"]["resolved"] == 1
    assert body["by_status"]["closed"] == 0
    assert body["by_severity"]["sev2"] == 2


def test_get_incident_includes_notes_on_request(
    client: TestClient, make_incident: Callable[..., dict]
) -> None:
    incident = make_incident()
    client.post(
        f"/api/v1/incidents/{incident['id']}/notes",
        json={"body": "Failover completed", "author": "ops"},
    )

    detail = client.get(
        f"/api/v1/incidents/{incident['id']}", params={"include": "notes"}
    ).json()
    assert [note["body"] for note in detail["notes"]] == ["Failover completed"]

    plain = client.get(f"/api/v1/incidents/{incident['id']}").json()
    assert plain["notes"] == []


def test_get_incident_returns_404_for_unknown_id(client: TestClient) -> None:
    response = client.get(f"/api/v1/incidents/{uuid.uuid4()}")

    assert response.status_code == 404
    assert response.json()["code"] == "incident_not_found"


def test_patch_sets_and_clears_resolved_at(
    client: TestClient, make_incident: Callable[..., dict]
) -> None:
    incident = make_incident()

    resolved = client.patch(
        f"/api/v1/incidents/{incident['id']}", json={"status": "resolved"}
    ).json()
    assert resolved["status"] == "resolved"
    assert resolved["resolved_at"] is not None

    reopened = client.patch(
        f"/api/v1/incidents/{incident['id']}", json={"status": "in_progress"}
    ).json()
    assert reopened["status"] == "in_progress"
    assert reopened["resolved_at"] is None


def test_patch_only_touches_provided_fields(
    client: TestClient, make_incident: Callable[..., dict]
) -> None:
    incident = make_incident(assignee="ravi")

    updated = client.patch(
        f"/api/v1/incidents/{incident['id']}", json={"severity": "sev1"}
    ).json()

    assert updated["severity"] == "sev1"
    assert updated["assignee"] == "ravi"
    assert updated["title"] == incident["title"]


def test_patch_can_clear_optional_field(
    client: TestClient, make_incident: Callable[..., dict]
) -> None:
    incident = make_incident(assignee="ravi")

    cleared = client.patch(
        f"/api/v1/incidents/{incident['id']}", json={"assignee": None}
    ).json()

    assert cleared["assignee"] is None


def test_patch_rejects_null_for_required_field(
    client: TestClient, make_incident: Callable[..., dict]
) -> None:
    incident = make_incident()

    response = client.patch(f"/api/v1/incidents/{incident['id']}", json={"title": None})

    assert response.status_code == 422
    assert response.json()["code"] == "invalid_field"


def test_delete_incident(client: TestClient, make_incident: Callable[..., dict]) -> None:
    incident = make_incident()

    assert client.delete(f"/api/v1/incidents/{incident['id']}").status_code == 204
    assert client.get(f"/api/v1/incidents/{incident['id']}").status_code == 404
