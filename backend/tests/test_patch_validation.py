"""PATCH validation and clean constraint errors, never a 500."""

from __future__ import annotations

from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.timeutils import utcnow


def _iso(offset: timedelta) -> str:
    return (utcnow() + offset).isoformat()


def test_patch_started_at_after_resolved_at_is_422(client: TestClient, make_incident) -> None:
    incident = make_incident(started_at=_iso(-timedelta(hours=3)))
    resolved = client.patch(
        f"/api/v1/incidents/{incident['id']}", json={"status": "resolved"}
    )
    assert resolved.status_code == 200

    # Within the future tolerance, but later than the recorded resolution.
    response = client.patch(
        f"/api/v1/incidents/{incident['id']}",
        json={"started_at": _iso(timedelta(minutes=4))},
    )

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "invalid_time_range"
    assert "resolved_at" in response.json()["detail"]


def test_patch_started_at_far_in_the_future_is_422(client: TestClient, make_incident) -> None:
    incident = make_incident()

    response = client.patch(
        f"/api/v1/incidents/{incident['id']}",
        json={"started_at": _iso(timedelta(hours=2))},
    )

    assert response.status_code == 422
    assert response.json()["code"] == "invalid_started_at"


def test_patch_started_at_close_to_now_is_accepted(client: TestClient, make_incident) -> None:
    incident = make_incident()

    response = client.patch(
        f"/api/v1/incidents/{incident['id']}",
        json={"started_at": _iso(timedelta(minutes=1))},
    )

    assert response.status_code == 200, response.text


def test_rejected_patch_does_not_change_the_incident(client: TestClient, make_incident) -> None:
    incident = make_incident(started_at=_iso(-timedelta(hours=2)))
    before = client.get(f"/api/v1/incidents/{incident['id']}").json()

    client.patch(
        f"/api/v1/incidents/{incident['id']}",
        json={"started_at": _iso(timedelta(hours=1)), "severity": "sev1"},
    )

    after = client.get(f"/api/v1/incidents/{incident['id']}").json()
    assert after["started_at"] == before["started_at"]
    assert after["severity"] == before["severity"]


def test_integrity_error_is_a_clean_409(client: TestClient, make_incident, monkeypatch) -> None:
    incident = make_incident()
    original = Session.commit
    state = {"raised": False}

    def commit_once_then_normal(self):
        if not state["raised"]:
            state["raised"] = True
            raise IntegrityError(
                "UPDATE incidents", {}, Exception("CHECK constraint failed: resolved_after_started")
            )
        return original(self)

    monkeypatch.setattr(Session, "commit", commit_once_then_normal)

    response = client.patch(f"/api/v1/incidents/{incident['id']}", json={"severity": "sev1"})

    assert response.status_code == 409, response.text
    body = response.json()
    assert body["code"] == "conflict"
    assert body["request_id"]
    assert "Traceback" not in response.text
