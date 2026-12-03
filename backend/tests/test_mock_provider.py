"""The offline mock must stay useful, data-grounded and honest about itself."""

from __future__ import annotations

import pytest

from app.ai.client import MockProvider
from app.ai.mock import DEMO_LABEL, read_prompt, root_cause_payload, summary_payload
from app.ai.prompts import PromptContext, build_prompt
from app.models.enums import InsightKind
from app.services.insight_service import parse_payload

GATEWAY_DESCRIPTION = "Ticket update webhooks are retried for hours and eventually dropped. Gateway logs show 502 responses from an upstream plugin host."
GATEWAY_NOTES = (
    "[2026-11-28T14:05:00] sofia.alvarez@support (update): The plugin container is OOM-killed roughly every 40 minutes; memory limit is 256Mi.",
    "[2026-11-28T15:38:00] liam.foster@integrations (comment): Raised the memory limit to 1Gi and disabled the unused attachment parser plugin that leaks buffers.",
)


def _context(status: str = "in_progress", notes: tuple[str, ...] = GATEWAY_NOTES) -> PromptContext:
    return PromptContext(
        title="Zendesk webhook retries failing with 502 from integration gateway (us-east-1)",
        severity="sev2",
        status=status,
        service="integration-gateway",
        reporter="priya.raman@support",
        assignee="jonas.keller@platform",
        started_at=None,
        resolved_at=None,
        description=GATEWAY_DESCRIPTION,
        notes=notes,
    )


def _reply(kind: InsightKind, context: PromptContext, provider: MockProvider | None = None):
    system, prompt = build_prompt(kind, context)
    response = (provider or MockProvider()).complete(system=system, prompt=prompt, max_tokens=512)
    return parse_payload(kind, response.text)


def test_prompt_reading_recovers_the_incident_fields() -> None:
    facts = read_prompt(build_prompt(InsightKind.summary, _context())[1])

    assert facts.service == "integration-gateway"
    assert facts.status == "in_progress"
    assert "502" in facts.description
    assert [note.author for note in facts.notes] == [
        "sofia.alvarez@support",
        "liam.foster@integrations",
    ]


def test_summary_quotes_error_codes_memory_limits_and_component() -> None:
    payload = _reply(InsightKind.summary, _context())
    summary = payload["summary"]
    key_points = " ".join(payload["key_points"])

    assert DEMO_LABEL in summary
    assert "integration-gateway" in summary
    assert "502" in summary
    assert "256Mi" in summary
    assert "1Gi" in summary
    assert "OOM-killed" in summary
    assert "256Mi" in key_points
    assert payload["key_points"]
    assert len(payload["key_points"]) <= 6


@pytest.mark.parametrize("status", ["open", "in_progress"])
def test_open_incident_is_never_described_as_mitigated_or_resolved(status: str) -> None:
    payload = _reply(InsightKind.summary, _context(status=status, notes=GATEWAY_NOTES[:1]))
    text = payload["summary"].lower()

    assert "mitigated" not in text
    assert "resolved" not in text
    assert "still ongoing" in text
    assert status.replace("_", " ") in text


@pytest.mark.parametrize("status", ["mitigated", "resolved", "closed"])
def test_resolved_statuses_are_reflected_in_the_summary(status: str) -> None:
    payload = _reply(InsightKind.summary, _context(status=status))
    text = payload["summary"].lower()

    assert status in text
    assert "still ongoing" not in text


def test_a_note_reporting_mitigation_allows_the_word() -> None:
    notes = (
        *GATEWAY_NOTES,
        "[2026-11-28T16:10:00] liam.foster@integrations (update): Webhook retries drained; incident mitigated at 16:10 while we wait for the parser fix.",
    )
    payload = _reply(InsightKind.summary, _context(status="open", notes=notes))
    text = payload["summary"].lower()

    assert "a note reports" in text
    assert "still ongoing" not in text


def test_root_cause_payload_is_demo_labelled_and_cites_the_evidence() -> None:
    payload = _reply(InsightKind.root_cause, _context())
    evidence = " ".join(payload["evidence"])
    next_steps = " ".join(payload["next_steps"])

    assert DEMO_LABEL in payload["likely_cause"]
    assert "no model" in payload["likely_cause"].lower()
    assert "256Mi" in evidence or "1Gi" in evidence
    assert "502" in evidence
    assert payload["confidence"] == 0.0
    assert "LLM_PROVIDER" in next_steps
    assert len(payload["evidence"]) >= 3


def test_mock_replies_are_deterministic() -> None:
    first = _reply(InsightKind.summary, _context())
    second = _reply(InsightKind.summary, _context())

    assert first == second


def test_mock_copes_with_an_incident_that_has_no_notes() -> None:
    payload = _reply(InsightKind.summary, _context(notes=()))
    summary = payload["summary"]

    assert DEMO_LABEL in summary
    assert "integration-gateway" in summary
    assert "still ongoing" in summary
    assert payload["key_points"]


def test_summary_payload_builder_skips_missing_details() -> None:
    payload = summary_payload("Title: Quiet incident\nCurrent status: open\nService: unknown\n")
    summary = payload["summary"]

    assert DEMO_LABEL in summary
    assert "No description was recorded" in summary
    assert "mitigated" not in summary.lower()
    assert root_cause_payload("Current status: open\nService: billing")["confidence"] == 0.0
