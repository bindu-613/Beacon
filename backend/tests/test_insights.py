"""Insight generation: payload validation, retries, CRUD, observability."""

from __future__ import annotations

import json
import logging
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.ai.base import LLMError, LLMResponse
from app.ai.client import build_provider
from app.api.deps import get_provider
from app.core.config import Settings
from app.core.logging import JsonFormatter
from app.models.ai_insight import AIInsight
from app.models.enums import InsightKind


class FakeProvider:
    """Records prompts and returns a canned reply (or a scripted failure)."""

    name = "fake"
    model = "fake-model-1"

    def __init__(self, replies: list[object] | None = None) -> None:
        self.calls: list[dict[str, str]] = []
        self.replies = replies

    def complete(self, *, system: str, prompt: str, max_tokens: int) -> LLMResponse:
        self.calls.append({"system": system, "prompt": prompt, "max_tokens": str(max_tokens)})
        reply = self.replies.pop(0) if self.replies else None
        if isinstance(reply, Exception):
            raise reply
        if reply is None:
            reply = json.dumps(
                {
                    "summary": "Database timeouts during checkout caused elevated latency.",
                    "key_points": ["Timeouts on the primary", "Impact limited to checkout"],
                }
            )
        return LLMResponse(text=str(reply), model=self.model, input_tokens=11, output_tokens=22)


class CaptureHandler(logging.Handler):
    """Formats records exactly like production so request IDs are visible."""

    def __init__(self) -> None:
        super().__init__()
        self.lines: list[str] = []
        self.setFormatter(JsonFormatter())

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(self.format(record))


ROOT_CAUSE_JSON = json.dumps(
    {
        "likely_cause": "Connection pool exhaustion on the primary database.",
        "confidence": 0.72,
        "evidence": ["Timeouts in the timeline", "Pool wait alerts"],
        "next_steps": ["Raise the pool size", "Add a statement timeout"],
    }
)


@pytest.fixture()
def provider(client: TestClient):
    fake = FakeProvider()
    client.app.dependency_overrides[get_provider] = lambda: fake
    yield fake
    client.app.dependency_overrides.pop(get_provider, None)


def _with_replies(client: TestClient, provider: FakeProvider, replies: list[object]) -> None:
    provider.replies = replies
    client.app.dependency_overrides[get_provider] = lambda: provider


def _llm_log_records(handler: CaptureHandler) -> list[dict]:
    records = [json.loads(line) for line in handler.lines]
    return [record for record in records if record.get("event") == "llm_call"]


# --------------------------------------------------------------------------- #
# generation
# --------------------------------------------------------------------------- #


def test_generate_summary_returns_201_with_ready_row(client: TestClient, make_incident, provider) -> None:
    incident = make_incident(description="Checkout 500s after the deploy.")

    response = client.post(
        f"/api/v1/incidents/{incident['id']}/insights", json={"kind": "summary"}
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["kind"] == "summary"
    assert body["status"] == "ready"
    assert body["model"] == "fake-model-1"
    assert body["content"]
    assert body["payload"]["summary"].startswith("Database timeouts")
    assert body["payload"]["key_points"] == [
        "Timeouts on the primary",
        "Impact limited to checkout",
    ]
    assert provider.calls and "TASK: summary" in provider.calls[0]["system"]


def test_generate_root_cause_returns_validated_payload(client: TestClient, make_incident, provider) -> None:
    incident = make_incident()
    _with_replies(client, provider, [ROOT_CAUSE_JSON])

    response = client.post(
        f"/api/v1/incidents/{incident['id']}/insights", json={"kind": "root_cause"}
    )

    assert response.status_code == 201, response.text
    payload = response.json()["payload"]
    assert payload["likely_cause"].startswith("Connection pool exhaustion")
    assert payload["confidence"] == 0.72
    assert payload["evidence"] == ["Timeouts in the timeline", "Pool wait alerts"]
    assert payload["next_steps"] == ["Raise the pool size", "Add a statement timeout"]
    assert "TASK: root_cause" in provider.calls[0]["system"]


def test_regenerating_updates_the_single_row(client: TestClient, make_incident, provider) -> None:
    incident = make_incident()
    url = f"/api/v1/incidents/{incident['id']}/insights"

    first = client.post(url, json={"kind": "summary"})
    second = client.post(url, json={"kind": "summary"})

    assert first.status_code == 201
    assert second.status_code == 200, "regeneration replaces the row, it is not a create"
    assert first.json()["id"] == second.json()["id"]
    listed = client.get(url).json()
    assert len(listed) == 1


def test_root_cause_and_summary_coexist_as_separate_rows(
    client: TestClient, make_incident, provider
) -> None:
    incident = make_incident()
    url = f"/api/v1/incidents/{incident['id']}/insights"

    assert client.post(url, json={"kind": "summary"}).status_code == 201
    _with_replies(client, provider, [ROOT_CAUSE_JSON])
    assert client.post(url, json={"kind": "root_cause"}).status_code == 201

    kinds = sorted(item["kind"] for item in client.get(url).json())
    assert kinds == ["root_cause", "summary"]


# --------------------------------------------------------------------------- #
# failure handling
# --------------------------------------------------------------------------- #


def test_invalid_json_is_retried_once_then_recorded(client: TestClient, make_incident, provider) -> None:
    incident = make_incident()
    _with_replies(client, provider, ["not json at all", "still not json"])

    response = client.post(
        f"/api/v1/incidents/{incident['id']}/insights", json={"kind": "summary"}
    )

    assert response.status_code == 502, response.text
    assert response.json()["code"] == "insight_generation_failed"
    assert len(provider.calls) == 2

    stored = client.get(f"/api/v1/incidents/{incident['id']}/insights").json()
    assert stored[0]["status"] == "failed"
    assert stored[0]["error"]


def test_malformed_root_cause_output_is_not_a_500(client: TestClient, make_incident, provider) -> None:
    incident = make_incident()
    _with_replies(client, provider, ["```json\n{oops}\n```", "<html>gateway error</html>"])

    response = client.post(
        f"/api/v1/incidents/{incident['id']}/insights", json={"kind": "root_cause"}
    )

    assert response.status_code == 502
    assert response.json()["code"] == "insight_generation_failed"
    stored = client.get(f"/api/v1/incidents/{incident['id']}/insights").json()
    assert stored[0]["status"] == "failed"
    assert stored[0]["content"] is None


def test_provider_failure_returns_clean_error_and_leaves_incident_untouched(
    client: TestClient, make_incident, provider
) -> None:
    incident = make_incident()
    detail_url = f"/api/v1/incidents/{incident['id']}?include=notes"
    before = client.get(detail_url).json()

    _with_replies(client, provider, [LLMError("upstream exploded"), LLMError("upstream exploded")])
    response = client.post(
        f"/api/v1/incidents/{incident['id']}/insights", json={"kind": "summary"}
    )

    assert response.status_code == 502
    body = response.json()
    assert set(body) == {"detail", "code", "request_id"}
    assert body["code"] == "insight_generation_failed"
    assert "Traceback" not in response.text
    assert "upstream exploded" not in response.text, "internal detail belongs on the row, not the API"

    after = client.get(detail_url).json()
    for field in ("title", "severity", "status", "updated_at", "resolved_at", "notes"):
        assert after[field] == before[field]

    stored = client.get(f"/api/v1/incidents/{incident['id']}/insights").json()
    assert stored[0]["status"] == "failed"
    assert "upstream exploded" in stored[0]["error"]


def test_timeout_is_retried_and_can_succeed(client: TestClient, make_incident, provider) -> None:
    incident = make_incident()
    _with_replies(client, provider, [LLMError("fake request timed out"), ROOT_CAUSE_JSON])

    response = client.post(
        f"/api/v1/incidents/{incident['id']}/insights", json={"kind": "root_cause"}
    )

    assert response.status_code == 201, response.text
    assert len(provider.calls) == 2


def test_non_retryable_error_fails_immediately(client: TestClient, make_incident, provider) -> None:
    incident = make_incident()
    _with_replies(client, provider, [LLMError("missing api key", retryable=False)])

    response = client.post(
        f"/api/v1/incidents/{incident['id']}/insights", json={"kind": "summary"}
    )

    assert response.status_code == 502
    assert len(provider.calls) == 1


def test_schema_mismatch_is_rejected(client: TestClient, make_incident, provider) -> None:
    incident = make_incident()
    _with_replies(
        client,
        provider,
        [json.dumps({"likely_cause": "x", "confidence": 42}), "{}"],
    )

    response = client.post(
        f"/api/v1/incidents/{incident['id']}/insights", json={"kind": "root_cause"}
    )

    assert response.status_code == 502
    assert len(provider.calls) == 2


# --------------------------------------------------------------------------- #
# request validation and conflicts
# --------------------------------------------------------------------------- #


def test_pending_row_conflicts(client: TestClient, make_incident, provider, db_session) -> None:
    incident = make_incident()
    db_session.add(
        AIInsight(incident_id=uuid.UUID(incident["id"]), kind="summary", status="pending")
    )
    db_session.commit()

    response = client.post(
        f"/api/v1/incidents/{incident['id']}/insights", json={"kind": "summary"}
    )

    assert response.status_code == 409
    assert response.json()["code"] == "insight_pending"


def test_unknown_incident_and_bad_kind(client: TestClient, provider) -> None:
    missing = client.post(
        "/api/v1/incidents/00000000-0000-0000-0000-000000000000/insights",
        json={"kind": "summary"},
    )
    assert missing.status_code == 404
    assert missing.json()["code"] == "incident_not_found"

    incident = client.post(
        "/api/v1/incidents", json={"title": "Latency spike", "reporter": "dana"}
    ).json()
    bad_kind = client.post(
        f"/api/v1/incidents/{incident['id']}/insights", json={"kind": "next_steps"}
    )
    assert bad_kind.status_code == 422
    assert bad_kind.json()["code"] == "validation_error"
    assert provider.calls == [], "an invalid kind must never reach the model"


def test_insight_of_another_incident_is_not_found(client: TestClient, make_incident, provider) -> None:
    first = make_incident()
    second = make_incident(title="Second incident")
    created = client.post(
        f"/api/v1/incidents/{first['id']}/insights", json={"kind": "summary"}
    ).json()

    response = client.get(f"/api/v1/incidents/{second['id']}/insights/{created['id']}")
    assert response.status_code == 404
    assert response.json()["code"] == "insight_not_found"


# --------------------------------------------------------------------------- #
# context handling, listing, deletion
# --------------------------------------------------------------------------- #


def test_notes_are_truncated_in_the_prompt(client: TestClient, make_incident, provider) -> None:
    incident = make_incident()
    long_note = "retry storm " * 400
    for index in range(3):
        note = client.post(
            f"/api/v1/incidents/{incident['id']}/notes",
            json={"body": f"{long_note}{index}", "author": "dana"},
        )
        assert note.status_code == 201

    response = client.post(
        f"/api/v1/incidents/{incident['id']}/insights", json={"kind": "summary"}
    )

    assert response.status_code == 201, response.text
    prompt = provider.calls[0]["prompt"]
    assert "[truncated]" in prompt
    assert len(prompt) < len(long_note) * 3
    assert prompt.count("retry storm") < 400 * 3


def test_prompt_carries_notes_status_and_grounding_rules(
    client: TestClient, make_incident, provider
) -> None:
    incident = make_incident(
        title="Checkout latency spike",
        status="in_progress",
        description="p99 latency 4.2s after deploy 4821; pg_stat_activity shows 98 idle-in-transaction",
    )
    note = client.post(
        f"/api/v1/incidents/{incident['id']}/notes",
        json={
            "body": "Rolled back deploy 4821 at 14:05; p99 back to 220ms. "
            "Permanent fix pending: rewrite the orders_lookup index.",
            "author": "alex.chen",
            "note_type": "update",
        },
    )
    assert note.status_code == 201

    response = client.post(
        f"/api/v1/incidents/{incident['id']}/insights", json={"kind": "summary"}
    )
    assert response.status_code == 201

    system = provider.calls[0]["system"]
    prompt = provider.calls[0]["prompt"]

    # The model must see the concrete incident detail, including the timeline notes...
    assert "Checkout latency spike" in prompt
    assert "Current status: in_progress" in prompt
    assert "deploy 4821" in prompt
    assert "Rolled back deploy 4821" in prompt
    assert "orders_lookup" in prompt
    assert "alex.chen" in prompt

    # ...and the system prompt must forbid invented detail and status inflation.
    rules = system.lower()
    assert "never invent" in rules
    assert "workaround" in rules
    assert "permanent fix" in rules
    assert "unknown" in rules
    assert "mitigated" in rules and "resolved" in rules


def test_real_provider_replaces_the_offline_stub_when_a_key_is_set() -> None:
    """With a key configured the API must talk to the real client, not the mock."""
    from app.ai.client import AnthropicProvider, MockProvider, OpenAIProvider

    anthropic = build_provider(
        Settings(_env_file=None, llm_provider="anthropic", anthropic_api_key="sk-ant-config-only")
    )
    assert isinstance(anthropic, AnthropicProvider)
    assert not isinstance(anthropic, MockProvider)
    assert anthropic.name == "anthropic"
    assert anthropic.model == "claude-3-5-haiku-latest"

    openai = build_provider(
        Settings(_env_file=None, llm_provider="openai", openai_api_key="sk-config-only")
    )
    assert isinstance(openai, OpenAIProvider)
    assert openai.model == "gpt-4o-mini"


def test_list_get_and_delete_insight(client: TestClient, make_incident, provider) -> None:
    incident = make_incident()
    url = f"/api/v1/incidents/{incident['id']}/insights"
    created = client.post(url, json={"kind": "summary"}).json()

    fetched = client.get(f"{url}/{created['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["id"] == created["id"]

    deleted = client.delete(f"{url}/{created['id']}")
    assert deleted.status_code == 204
    assert client.get(url).json() == []
    assert client.get(f"{url}/{created['id']}").status_code == 404


def test_deleting_incident_cascades_to_insights(
    client: TestClient, make_incident, provider, db_session
) -> None:
    incident = make_incident()
    url = f"/api/v1/incidents/{incident['id']}/insights"
    assert client.post(url, json={"kind": "summary"}).status_code == 201
    _with_replies(client, provider, [ROOT_CAUSE_JSON])
    assert client.post(url, json={"kind": "root_cause"}).status_code == 201

    deleted = client.delete(f"/api/v1/incidents/{incident['id']}")
    assert deleted.status_code == 204
    assert client.get(url).status_code == 404

    db_session.expire_all()
    assert db_session.scalar(select(func.count()).select_from(AIInsight)) == 0


# --------------------------------------------------------------------------- #
# observability
# --------------------------------------------------------------------------- #


def test_successful_call_logs_one_structured_line(client: TestClient, make_incident, provider) -> None:
    handler = CaptureHandler()
    llm_logger = logging.getLogger("incident_tracker.llm")
    llm_logger.addHandler(handler)
    try:
        incident = make_incident()
        response = client.post(
            f"/api/v1/incidents/{incident['id']}/insights",
            json={"kind": "summary"},
            headers={"x-request-id": "req-insight-42"},
        )
    finally:
        llm_logger.removeHandler(handler)

    assert response.status_code == 201
    records = _llm_log_records(handler)
    assert len(records) == 1, "exactly one log line per LLM call"

    record = records[0]
    assert record["provider"] == "fake"
    assert record["model"] == "fake-model-1"
    assert record["success"] is True
    assert record["attempts"] == 1
    assert isinstance(record["latency_ms"], (int, float))
    assert record["input_tokens"] == 11
    assert record["output_tokens"] == 22
    assert record["request_id"] == "req-insight-42"
    assert record["insight_kind"] == "summary"

    # The prompt and note text must never be logged.
    logged = json.dumps(records)
    assert "TASK: summary" not in logged
    assert provider.calls[0]["prompt"][:40] not in logged


def test_failed_call_logs_success_false(client: TestClient, make_incident, provider) -> None:
    handler = CaptureHandler()
    llm_logger = logging.getLogger("incident_tracker.llm")
    llm_logger.addHandler(handler)
    try:
        incident = make_incident()
        _with_replies(client, provider, [LLMError("upstream boom"), LLMError("upstream boom")])
        response = client.post(
            f"/api/v1/incidents/{incident['id']}/insights", json={"kind": "root_cause"}
        )
    finally:
        llm_logger.removeHandler(handler)

    assert response.status_code == 502
    records = _llm_log_records(handler)
    assert len(records) == 1
    assert records[0]["success"] is False
    assert records[0]["attempts"] == 2
    assert "upstream boom" in records[0]["error"]


def test_api_key_never_appears_in_logs(client: TestClient, make_incident, provider) -> None:
    secret = "sk-test-should-never-be-logged-0123456789"
    handler = CaptureHandler()
    llm_logger = logging.getLogger("incident_tracker.llm")
    llm_logger.addHandler(handler)
    try:
        incident = make_incident()
        _with_replies(client, provider, [LLMError(f"request failed with key {secret}")])
        client.post(f"/api/v1/incidents/{incident['id']}/insights", json={"kind": "summary"})
    finally:
        llm_logger.removeHandler(handler)

    assert secret not in "\n".join(handler.lines)


# --------------------------------------------------------------------------- #
# configuration safety
# --------------------------------------------------------------------------- #


def test_default_provider_is_offline_mock() -> None:
    settings = Settings(_env_file=None)
    assert settings.llm_provider == "mock"
    assert build_provider(settings).name == "mock"


@pytest.mark.parametrize("kind", [InsightKind.summary, InsightKind.root_cause])
def test_mock_provider_output_matches_the_schema(kind: InsightKind) -> None:
    """The offline default must return valid JSON for every insight kind."""
    from app.ai.prompts import PromptContext, build_prompt
    from app.services.insight_service import parse_payload

    provider = build_provider(Settings(_env_file=None))
    system, prompt = build_prompt(
        kind,
        PromptContext(
            title="Checkout latency spike",
            severity="sev2",
            status="open",
            service="core-api",
            reporter="dana",
            assignee=None,
            started_at=None,
            resolved_at=None,
            description="Timeouts after deploy",
            notes=("2026-12-03T10:00:00Z dana (comment): pool saturated",),
        ),
    )

    reply = provider.complete(system=system, prompt=prompt, max_tokens=256)
    payload = parse_payload(kind, reply.text)

    if kind is InsightKind.summary:
        assert payload["summary"]
        assert payload["key_points"]
    else:
        assert payload["likely_cause"]
        assert 0.0 <= payload["confidence"] <= 1.0
        assert payload["next_steps"]


def test_missing_api_key_is_a_clear_error_not_a_crash(client: TestClient) -> None:
    settings = Settings(
        _env_file=None, llm_provider="anthropic", llm_api_key=None, anthropic_api_key=None
    )
    provider = build_provider(settings)
    assert provider.name == "anthropic"

    with pytest.raises(LLMError) as excinfo:
        provider.complete(system="system", prompt="prompt", max_tokens=16)

    assert excinfo.value.retryable is False
    assert "API_KEY" in str(excinfo.value)

    # The app itself still serves traffic without any key configured.
    assert client.get("/health").status_code == 200
