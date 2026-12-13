"""User-supplied strings are trimmed once, in the input schemas, for create and PATCH."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

INCIDENTS = "/api/v1/incidents"


def _notes_url(incident: dict) -> str:
    return f"{INCIDENTS}/{incident['id']}/notes"


def test_padded_incident_fields_are_stored_trimmed(client: TestClient) -> None:
    response = client.post(
        INCIDENTS,
        json={
            "title": "  Checkout latency spike \t",
            "description": "\n  Orders time out.  \n",
            "service": "  core-api  ",
            "reporter": "  dana.whitfield  ",
            "assignee": "  marcus.lee ",
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["title"] == "Checkout latency spike"
    assert body["description"] == "Orders time out."
    assert body["service"] == "core-api"
    assert body["reporter"] == "dana.whitfield"
    assert body["assignee"] == "marcus.lee"

    stored = client.get(f"{INCIDENTS}/{body['id']}").json()
    assert stored["title"] == "Checkout latency spike"


@pytest.mark.parametrize("field", ["title", "reporter"])
def test_whitespace_only_required_incident_fields_are_rejected(
    client: TestClient, field: str
) -> None:
    payload = {"title": "Checkout latency spike", "reporter": "dana"}
    payload[field] = " \t\n "
    response = client.post(INCIDENTS, json=payload)
    assert response.status_code == 422
    assert [issue["loc"][-1] for issue in response.json()["detail"]] == [field]


def test_title_length_is_checked_after_trimming(client: TestClient) -> None:
    response = client.post(INCIDENTS, json={"title": "  ab  ", "reporter": "dana"})
    assert response.status_code == 422


@pytest.mark.parametrize("field", ["description", "service", "assignee"])
def test_blank_optional_incident_fields_become_null(client: TestClient, field: str) -> None:
    payload = {"title": "Checkout latency spike", "reporter": "dana", field: "   "}
    response = client.post(INCIDENTS, json=payload)
    assert response.status_code == 201
    assert response.json()[field] is None


def test_internal_whitespace_and_newlines_are_kept(client: TestClient, make_incident) -> None:
    incident = make_incident(title="Two  spaces   inside")
    assert incident["title"] == "Two  spaces   inside"

    body = "Step 1: drained the queue.\n\n  - indented bullet\nStep 2: restarted."
    response = client.post(
        _notes_url(incident), json={"body": f"\n\n{body}\n  ", "author": " oncall "}
    )
    assert response.status_code == 201
    note = response.json()
    assert note["body"] == body
    assert note["author"] == "oncall"


@pytest.mark.parametrize("field", ["body", "author"])
def test_whitespace_only_note_fields_are_rejected(
    client: TestClient, make_incident, field: str
) -> None:
    incident = make_incident()
    payload = {"body": "rolled back", "author": "oncall"}
    payload[field] = "   \n\t"
    response = client.post(_notes_url(incident), json=payload)
    assert response.status_code == 422
    assert [issue["loc"][-1] for issue in response.json()["detail"]] == [field]


def test_patch_trims_like_create(client: TestClient, make_incident) -> None:
    incident = make_incident()
    response = client.patch(
        f"{INCIDENTS}/{incident['id']}",
        json={"title": "  Renamed incident  ", "service": " billing ", "assignee": " amara "},
    )
    assert response.status_code == 200
    body = response.json()
    assert (body["title"], body["service"], body["assignee"]) == (
        "Renamed incident",
        "billing",
        "amara",
    )


@pytest.mark.parametrize("field", ["title", "reporter"])
def test_patch_rejects_whitespace_only_required_fields(
    client: TestClient, make_incident, field: str
) -> None:
    incident = make_incident()
    response = client.patch(f"{INCIDENTS}/{incident['id']}", json={field: "    "})
    assert response.status_code == 422
    unchanged = client.get(f"{INCIDENTS}/{incident['id']}").json()
    assert unchanged[field] == incident[field]


def test_patch_with_a_blank_optional_field_clears_it(client: TestClient, make_incident) -> None:
    incident = make_incident(assignee="marcus.lee")
    response = client.patch(f"{INCIDENTS}/{incident['id']}", json={"assignee": "  "})
    assert response.status_code == 200
    assert response.json()["assignee"] is None


def test_note_patch_trims_and_rejects_blank_body(client: TestClient, make_incident) -> None:
    incident = make_incident()
    note = client.post(_notes_url(incident), json={"body": "first", "author": "oncall"}).json()
    url = f"{_notes_url(incident)}/{note['id']}"

    trimmed = client.patch(url, json={"body": "  line one\nline two  "})
    assert trimmed.status_code == 200
    assert trimmed.json()["body"] == "line one\nline two"

    assert client.patch(url, json={"body": "  \n "}).status_code == 422
