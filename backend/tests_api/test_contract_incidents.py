"""Incidents, notes and system endpoints over HTTP: status codes and shapes."""

from __future__ import annotations

import uuid

import httpx
import pytest

from tests_api.conftest import API
from tests_api.contracts import (
    Health,
    Incident,
    IncidentDetail,
    Note,
    NotePage,
    Stats,
    assert_error,
)


def test_health_reports_demo_mode_and_a_request_id(api: httpx.Client) -> None:
    response = api.get("/health")
    assert response.status_code == 200
    health = Health.model_validate(response.json())
    assert health.ai_mode == "demo"
    assert response.headers["x-request-id"]


def test_a_caller_supplied_request_id_is_echoed(api: httpx.Client) -> None:
    request_id = f"contract-{uuid.uuid4()}"
    response = api.get("/health", headers={"X-Request-ID": request_id})
    assert response.headers["x-request-id"] == request_id


def test_create_returns_201_and_the_incident(api: httpx.Client, unique) -> None:
    title = unique("Create contract")
    response = api.post(
        f"{API}/incidents", json={"title": title, "reporter": "api-tests", "severity": "sev2"}
    )
    assert response.status_code == 201
    incident = Incident.model_validate(response.json())
    assert incident.title == title
    assert incident.status == "open"  # default
    assert incident.resolved_at is None


@pytest.mark.xfail(
    strict=True,
    reason="README promises trimmed strings, but the API stores surrounding spaces as sent "
    "(only the UI trims). Open question: fix the API or the README.",
)
def test_create_trims_surrounding_whitespace(api: httpx.Client, unique) -> None:
    title = unique("Trim contract")
    response = api.post(
        f"{API}/incidents", json={"title": f"  {title}  ", "reporter": "  api-tests  "}
    )
    assert response.status_code == 201
    assert response.json()["title"] == title
    assert response.json()["reporter"] == "api-tests"


def test_get_returns_the_incident_and_embeds_notes_on_request(
    api: httpx.Client, make_incident
) -> None:
    created = make_incident()
    api.post(
        f"{API}/incidents/{created['id']}/notes",
        json={"body": "first look", "author": "api-tests"},
    )

    plain = api.get(f"{API}/incidents/{created['id']}")
    assert plain.status_code == 200
    assert IncidentDetail.model_validate(plain.json()).notes == []

    detail = api.get(f"{API}/incidents/{created['id']}", params={"include": "notes"})
    assert detail.status_code == 200
    notes = IncidentDetail.model_validate(detail.json()).notes
    assert [note.body for note in notes] == ["first look"]


def test_unknown_incident_is_404_with_an_error_body(api: httpx.Client) -> None:
    response = api.get(f"{API}/incidents/{uuid.uuid4()}")
    assert_error(response, 404, "incident_not_found")


def test_malformed_id_is_422(api: httpx.Client) -> None:
    response = api.get(f"{API}/incidents/not-a-uuid")
    assert_error(response, 422, "validation_error")


def test_validation_failures_list_each_field(api: httpx.Client) -> None:
    response = api.post(
        f"{API}/incidents", json={"title": "x", "reporter": "", "severity": "sev9"}
    )
    body = assert_error(response, 422, "validation_error")
    assert isinstance(body.detail, list)
    fields = {issue.loc[-1] for issue in body.detail}
    assert {"title", "reporter", "severity"} <= fields


def test_an_unknown_filter_value_is_422(api: httpx.Client) -> None:
    response = api.get(f"{API}/incidents", params={"status": "on_fire"})
    assert_error(response, 422, "validation_error")


def test_patch_updates_status_and_severity(api: httpx.Client, make_incident) -> None:
    created = make_incident(severity="sev3")
    response = api.patch(
        f"{API}/incidents/{created['id']}", json={"status": "mitigated", "severity": "sev1"}
    )
    assert response.status_code == 200
    updated = Incident.model_validate(response.json())
    assert (updated.status, updated.severity) == ("mitigated", "sev1")


def test_patch_rejects_an_invalid_status(api: httpx.Client, make_incident) -> None:
    created = make_incident()
    response = api.patch(f"{API}/incidents/{created['id']}", json={"status": "done"})
    assert_error(response, 422, "validation_error")


def test_delete_is_204_then_404(api: httpx.Client, make_incident) -> None:
    created = make_incident()
    assert api.delete(f"{API}/incidents/{created['id']}").status_code == 204
    assert_error(api.get(f"{API}/incidents/{created['id']}"), 404, "incident_not_found")


def test_stats_shape(api: httpx.Client) -> None:
    response = api.get(f"{API}/incidents/stats")
    assert response.status_code == 200
    stats = Stats.model_validate(response.json())
    assert stats.total == sum(stats.by_status.values())


def test_notes_create_and_list(api: httpx.Client, make_incident) -> None:
    created = make_incident()
    url = f"{API}/incidents/{created['id']}/notes"

    response = api.post(url, json={"body": "rolled back", "author": "api-tests", "note_type": "update"})
    assert response.status_code == 201
    note = Note.model_validate(response.json())
    assert str(note.incident_id) == created["id"]

    page = NotePage.model_validate(api.get(url).json())
    assert page.total == 1 and page.items[0].id == note.id


def test_note_on_unknown_incident_is_404(api: httpx.Client) -> None:
    response = api.post(
        f"{API}/incidents/{uuid.uuid4()}/notes", json={"body": "hi", "author": "api-tests"}
    )
    assert_error(response, 404, "incident_not_found")


def test_empty_note_is_422(api: httpx.Client, make_incident) -> None:
    created = make_incident()
    response = api.post(
        f"{API}/incidents/{created['id']}/notes", json={"body": "", "author": "api-tests"}
    )
    assert_error(response, 422, "validation_error")
