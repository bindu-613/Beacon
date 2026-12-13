"""AI insight endpoints over HTTP, against the offline mock provider."""

from __future__ import annotations

import uuid

import httpx

from tests_api.conftest import API
from tests_api.contracts import Insight, assert_error


def test_generate_is_201_then_regenerate_is_200(api: httpx.Client, make_incident) -> None:
    created = make_incident(description="Checkout fails with ERR_DB_TIMEOUT on orders-db.")
    url = f"{API}/incidents/{created['id']}/insights"

    first = api.post(url, json={"kind": "summary"})
    assert first.status_code == 201
    insight = Insight.model_validate(first.json())
    assert insight.status == "ready" and insight.model == "mock-local"
    assert insight.payload and insight.payload["summary"]

    again = api.post(url, json={"kind": "summary"})
    assert again.status_code == 200
    # One current row per kind: regenerating replaces rather than appends.
    assert Insight.model_validate(again.json()).id == insight.id
    listed = [Insight.model_validate(item) for item in api.get(url).json()]
    assert [item.kind for item in listed] == ["summary"]


def test_root_cause_payload_shape(api: httpx.Client, make_incident) -> None:
    created = make_incident(description="Workers crash with OOMKilled at 512Mi.")
    response = api.post(f"{API}/incidents/{created['id']}/insights", json={"kind": "root_cause"})
    assert response.status_code == 201
    payload = Insight.model_validate(response.json()).payload or {}
    assert set(payload) == {"likely_cause", "confidence", "evidence", "next_steps"}
    assert 0.0 <= payload["confidence"] <= 1.0


def test_unknown_kind_is_422(api: httpx.Client, make_incident) -> None:
    created = make_incident()
    response = api.post(f"{API}/incidents/{created['id']}/insights", json={"kind": "poem"})
    assert_error(response, 422, "validation_error")


def test_insight_for_unknown_incident_is_404(api: httpx.Client) -> None:
    response = api.post(f"{API}/incidents/{uuid.uuid4()}/insights", json={"kind": "summary"})
    assert_error(response, 404, "incident_not_found")


def test_delete_insight_is_204_then_404(api: httpx.Client, make_incident) -> None:
    created = make_incident()
    url = f"{API}/incidents/{created['id']}/insights"
    insight_id = api.post(url, json={"kind": "summary"}).json()["id"]

    assert api.delete(f"{url}/{insight_id}").status_code == 204
    assert_error(api.get(f"{url}/{insight_id}"), 404, "insight_not_found")
