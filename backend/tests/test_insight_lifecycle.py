"""Abandoned pending rows and concurrent first inserts."""

from __future__ import annotations

import json
import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.ai.base import LLMError, LLMResponse
from app.api.deps import get_provider
from app.core.config import Settings, get_settings
from app.core.timeutils import utcnow
from app.models.ai_insight import AIInsight
from app.services import insight_service
from app.services.insight_service import stale_pending_after

SUMMARY_JSON = json.dumps(
    {
        "summary": "Import validation failed on a byte-order-mark header.",
        "key_points": ["BOM parsed into the first header"],
    }
)


class FakeProvider:
    name = "fake"
    model = "fake-model-1"

    def __init__(self, replies: list[object] | None = None) -> None:
        self.calls = 0
        self.replies = replies or [SUMMARY_JSON]

    def complete(self, *, system: str, prompt: str, max_tokens: int) -> LLMResponse:
        self.calls += 1
        reply = self.replies.pop(0) if self.replies else SUMMARY_JSON
        if isinstance(reply, Exception):
            raise reply
        return LLMResponse(text=str(reply), model=self.model)


@pytest.fixture()
def provider(client: TestClient) -> FakeProvider:
    fake = FakeProvider()
    client.app.dependency_overrides[get_provider] = lambda: fake
    yield fake
    client.app.dependency_overrides.pop(get_provider, None)


def _pending_row(incident_id: str, status: str, age_seconds: int) -> AIInsight:
    row = AIInsight(
        incident_id=uuid.UUID(incident_id), kind="summary", status=status
    )
    row.updated_at = utcnow() - timedelta(seconds=age_seconds)
    return row


def _stale_age(settings: Settings) -> int:
    return int(stale_pending_after(settings).total_seconds()) + 5


def test_fresh_pending_row_still_conflicts(client: TestClient, make_incident, provider, db_session) -> None:
    incident = make_incident()
    db_session.add(_pending_row(incident["id"], "pending", age_seconds=0))
    db_session.commit()

    response = client.post(
        f"/api/v1/incidents/{incident['id']}/insights", json={"kind": "summary"}
    )

    assert response.status_code == 409
    assert response.json()["code"] == "insight_pending"
    assert provider.calls == 0, "a running generation must not be restarted"


def test_stale_pending_row_is_taken_over(client: TestClient, make_incident, provider, db_session) -> None:
    incident = make_incident()
    db_session.add(_pending_row(incident["id"], "pending", age_seconds=_stale_age(get_settings())))
    db_session.commit()

    response = client.post(
        f"/api/v1/incidents/{incident['id']}/insights", json={"kind": "summary"}
    )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "ready"
    assert response.json()["model"] == "fake-model-1"
    assert provider.calls == 1


def test_stale_pending_row_that_fails_is_recorded_failed(
    client: TestClient, make_incident, provider, db_session
) -> None:
    incident = make_incident()
    db_session.add(_pending_row(incident["id"], "pending", age_seconds=_stale_age(get_settings())))
    db_session.commit()
    provider.replies = [LLMError("upstream down"), LLMError("upstream down")]

    response = client.post(
        f"/api/v1/incidents/{incident['id']}/insights", json={"kind": "summary"}
    )

    assert response.status_code == 502
    stored = client.get(f"/api/v1/incidents/{incident['id']}/insights").json()
    assert stored[0]["status"] == "failed"
    assert stored[0]["error"]


def test_pending_threshold_derives_from_the_llm_budget() -> None:
    settings = Settings(_env_file=None, llm_timeout_seconds=20, llm_max_retries=1)
    # 20s per attempt x 2 attempts + 30s cushion.
    assert stale_pending_after(settings) == timedelta(seconds=70)


def _force_racing_lookup(monkeypatch: pytest.MonkeyPatch) -> None:
    """First lookup misses, as it would for the request that lost the race."""
    original = insight_service._load_row
    calls = {"count": 0}

    def racing_load(db: Session, incident_id, kind):
        calls["count"] += 1
        if calls["count"] == 1:
            return None
        return original(db, incident_id, kind)

    monkeypatch.setattr(insight_service, "_load_row", racing_load)


def test_concurrent_insert_of_a_pending_row_returns_409(
    client: TestClient, make_incident, provider, db_session, monkeypatch
) -> None:
    incident = make_incident()
    db_session.add(AIInsight(incident_id=uuid.UUID(incident["id"]), kind="summary", status="pending"))
    db_session.commit()
    _force_racing_lookup(monkeypatch)

    response = client.post(
        f"/api/v1/incidents/{incident['id']}/insights", json={"kind": "summary"}
    )

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "insight_pending"


def test_concurrent_insert_of_a_ready_row_regenerates_it(
    client: TestClient, make_incident, provider, db_session, monkeypatch
) -> None:
    incident = make_incident()
    db_session.add(AIInsight(incident_id=uuid.UUID(incident["id"]), kind="summary", status="ready"))
    db_session.commit()
    _force_racing_lookup(monkeypatch)

    response = client.post(
        f"/api/v1/incidents/{incident['id']}/insights", json={"kind": "summary"}
    )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "ready"
    assert provider.calls == 1
