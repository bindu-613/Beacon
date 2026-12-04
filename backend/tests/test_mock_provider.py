"""The offline mock must stay useful, data-grounded and honest about itself."""

from __future__ import annotations

import random

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.client import MockProvider
from app.ai.mock import DEMO_LABEL, read_prompt, root_cause_payload, summary_payload
from app.ai.prompts import PromptContext, build_prompt
from app.core.config import Settings
from app.models.enums import InsightKind
from app.models.incident import Incident
from app.seed import seed_incidents
from app.services.insight_service import build_context, parse_payload

GATEWAY_DESCRIPTION = "Ticket update webhooks are retried for hours and eventually dropped. Gateway logs show 502 responses from an upstream plugin host."
GATEWAY_NOTES = (
    "[2026-11-28T14:05:00] sofia.alvarez@support (update): The plugin container is OOM-killed roughly every 40 minutes; memory limit is 256Mi.",
    "[2026-11-28T15:38:00] liam.foster@integrations (comment): Raised the memory limit to 1Gi and disabled the unused attachment parser plugin that leaks buffers.",
)


def _context(
    status: str = "in_progress",
    notes: tuple[str, ...] = GATEWAY_NOTES,
    description: str = GATEWAY_DESCRIPTION,
) -> PromptContext:
    return PromptContext(
        title="Zendesk webhook retries failing with 502 from integration gateway (us-east-1)",
        severity="sev2",
        status=status,
        service="integration-gateway",
        reporter="priya.raman@support",
        assignee="jonas.keller@platform",
        started_at=None,
        resolved_at=None,
        description=description,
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


@pytest.mark.parametrize(
    "phrase",
    ["not resolved yet", "still unresolved", "not mitigated", "hasn't been resolved"],
)
def test_negated_resolution_words_do_not_report_a_resolution(phrase: str) -> None:
    notes = (
        f"[2026-11-28T16:10:00] dana@support (update): Checkout is {phrase} as of 16:10.",
    )
    payload = _reply(InsightKind.summary, _context(status="in_progress", notes=notes))
    summary = payload["summary"].lower()

    assert "a note reports" not in summary
    assert "still ongoing" in summary


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("HTTP 502 from the gateway", "502"),
        ("Every request returned 503 after the deploy", "503"),
        ("Provider status 429 during the spike", "429"),
        ("checkout errors: 500 on submit", "500"),
    ],
)
def test_http_codes_near_status_words_are_counted(text: str, code: str) -> None:
    payload = _reply(InsightKind.summary, _context(description=text, notes=()))

    assert code in payload["summary"]


def test_numbers_that_are_not_http_codes_are_ignored() -> None:
    payload = _reply(
        InsightKind.summary,
        _context(
            description=(
                "p95 rose from 400ms to 6s; 500k events queued, 450 tenants affected, "
                "50200 retries pending."
            ),
            notes=(),
        ),
    )
    summary = payload["summary"].lower()
    key_points = " ".join(payload["key_points"]).lower()

    # The numbers are quoted as part of the description, but never claimed as codes.
    assert "http error codes" not in summary
    assert "error codes in the data" not in key_points


def test_seeded_incidents_still_produce_grounded_summaries(db_session: Session) -> None:
    seed_incidents(db_session, count=50, reset=True, rng=random.Random(11))
    db_session.expire_all()
    incidents = list(db_session.scalars(select(Incident)))
    assert len(incidents) == 50

    settings = Settings(_env_file=None)
    summaries = []
    for incident in incidents:
        context, _ = build_context(db_session, incident, settings)
        payload = summary_payload(build_prompt(InsightKind.summary, context)[1])
        assert DEMO_LABEL in payload["summary"]
        assert payload["summary"].strip()
        summaries.append(payload["summary"])

    combined = " ".join(summaries)
    # The seeded 500 / 502 / 401 scenarios keep their codes after the tightening.
    assert "HTTP error codes" in combined
    assert "500" in combined
    assert "502" in combined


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
