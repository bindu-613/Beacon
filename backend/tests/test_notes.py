from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import datetime

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.incident_note import IncidentNote


def test_create_and_list_notes_in_chronological_order(
    client: TestClient, make_incident: Callable[..., dict]
) -> None:
    incident = make_incident()
    bodies = [
        "Triage started, checking queue depth",
        "Rolled back deploy 4821",
        "Error rate back to baseline",
    ]

    for body in bodies:
        response = client.post(
            f"/api/v1/incidents/{incident['id']}/notes",
            json={"body": body, "author": "oncall@platform"},
        )
        assert response.status_code == 201, response.text
        assert response.json()["note_type"] == "comment"

    listed = client.get(f"/api/v1/incidents/{incident['id']}/notes").json()

    assert listed["total"] == 3
    assert [note["body"] for note in listed["items"]] == bodies
    assert listed["items"][0]["incident_id"] == incident["id"]


def test_notes_pagination(
    client: TestClient, make_incident: Callable[..., dict]
) -> None:
    incident = make_incident()
    for index in range(3):
        client.post(
            f"/api/v1/incidents/{incident['id']}/notes",
            json={"body": f"note {index}", "author": "oncall@platform"},
        )

    page = client.get(
        f"/api/v1/incidents/{incident['id']}/notes", params={"limit": 2, "offset": 2}
    ).json()

    assert page["total"] == 3
    assert page["limit"] == 2
    assert page["offset"] == 2
    assert len(page["items"]) == 1


def test_note_type_can_be_set(
    client: TestClient, make_incident: Callable[..., dict]
) -> None:
    incident = make_incident()

    response = client.post(
        f"/api/v1/incidents/{incident['id']}/notes",
        json={"body": "Alert fired", "author": "monitoring", "note_type": "system"},
    )

    assert response.status_code == 201
    assert response.json()["note_type"] == "system"


def test_update_note_body(
    client: TestClient, make_incident: Callable[..., dict]
) -> None:
    incident = make_incident()
    note = client.post(
        f"/api/v1/incidents/{incident['id']}/notes",
        json={"body": "Initial triage", "author": "oncall@platform"},
    ).json()

    updated = client.patch(
        f"/api/v1/incidents/{incident['id']}/notes/{note['id']}",
        json={"body": "Initial triage, escalating to integrations"},
    )

    assert updated.status_code == 200
    assert updated.json()["body"] == "Initial triage, escalating to integrations"


def test_delete_note(
    client: TestClient, make_incident: Callable[..., dict]
) -> None:
    incident = make_incident()
    note = client.post(
        f"/api/v1/incidents/{incident['id']}/notes",
        json={"body": "Duplicate note", "author": "oncall@platform"},
    ).json()

    assert (
        client.delete(
            f"/api/v1/incidents/{incident['id']}/notes/{note['id']}"
        ).status_code
        == 204
    )
    listed = client.get(f"/api/v1/incidents/{incident['id']}/notes").json()
    assert listed["total"] == 0


def test_notes_require_an_existing_incident(client: TestClient) -> None:
    missing = uuid.uuid4()

    listed = client.get(f"/api/v1/incidents/{missing}/notes")
    created = client.post(
        f"/api/v1/incidents/{missing}/notes",
        json={"body": "orphan", "author": "oncall@platform"},
    )

    assert listed.status_code == 404
    assert created.status_code == 404
    assert created.json()["code"] == "incident_not_found"


def test_note_from_another_incident_is_not_found(
    client: TestClient, make_incident: Callable[..., dict]
) -> None:
    first = make_incident()
    second = make_incident(title="Second incident")
    note = client.post(
        f"/api/v1/incidents/{first['id']}/notes",
        json={"body": "scoped note", "author": "oncall@platform"},
    ).json()

    response = client.patch(
        f"/api/v1/incidents/{second['id']}/notes/{note['id']}", json={"body": "hijack"}
    )

    assert response.status_code == 404
    assert response.json()["code"] == "note_not_found"


def test_note_mutations_bump_the_incident_updated_at(
    client: TestClient, make_incident: Callable[..., dict]
) -> None:
    incident = make_incident()
    detail_url = f"/api/v1/incidents/{incident['id']}"

    def updated_at() -> datetime:
        return datetime.fromisoformat(client.get(detail_url).json()["updated_at"])

    before = updated_at()

    note = client.post(
        f"{detail_url}/notes",
        json={"body": "Triage started", "author": "oncall@platform"},
    ).json()
    after_create = updated_at()
    assert after_create > before, "creating a note must bump the incident"

    assert client.patch(
        f"{detail_url}/notes/{note['id']}", json={"body": "Triage started, escalating"}
    ).status_code == 200
    after_update = updated_at()
    assert after_update > after_create, "editing a note must bump the incident"

    assert client.delete(f"{detail_url}/notes/{note['id']}").status_code == 204
    after_delete = updated_at()
    assert after_delete > after_update, "deleting a note must bump the incident"


def test_deleting_an_incident_cascades_its_notes(
    client: TestClient, make_incident: Callable[..., dict], db_session: Session
) -> None:
    incident = make_incident()
    client.post(
        f"/api/v1/incidents/{incident['id']}/notes",
        json={"body": "will be cascaded", "author": "oncall@platform"},
    )
    assert db_session.scalar(select(func.count()).select_from(IncidentNote)) == 1

    assert client.delete(f"/api/v1/incidents/{incident['id']}").status_code == 204

    db_session.expire_all()
    assert db_session.scalar(select(func.count()).select_from(IncidentNote)) == 0
