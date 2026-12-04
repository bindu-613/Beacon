"""Deterministic offline stand-in for a hosted model.

This is not an LLM. It reads the rendered incident prompt and assembles a reply
that quotes the concrete details it finds — component, HTTP error codes, memory
limits, the latest note — so the demo is readable without a key, while every
reply carries the "Demo mode: sample AI output" label so it can never be mistaken
for a model's analysis.

Status wording is bound to the data: "mitigated"/"resolved" appear only when the
incident status says so or a note explicitly reports it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

DEMO_LABEL = "Demo mode: sample AI output"

_RESOLVED_STATUSES = {"mitigated", "resolved", "closed"}
_RESOLVED_IN_NOTE = re.compile(r"\b(mitigated|resolved|closed)\b", re.IGNORECASE)
#: Words that turn a resolution word into its opposite ("not resolved yet").
_NEGATION = re.compile(
    r"\b(?:not|never|no longer|isn'?t|wasn'?t|aren'?t|hasn'?t|has not|have not)\b",
    re.IGNORECASE,
)
#: A number is only an HTTP code when a status word sits next to it.
_CONTEXT_WORDS = r"(?:http|https|status|error|errors|response|responses|return|returns|returned)"
_CODE_AFTER_CONTEXT = re.compile(
    rf"\b{_CONTEXT_WORDS}\b[^.;\n]{{0,40}}?\b([45]\d{{2}})\b", re.IGNORECASE
)
_CODE_BEFORE_CONTEXT = re.compile(
    rf"\b([45]\d{{2}})\b[^.;\n]{{0,20}}?\b{_CONTEXT_WORDS}\b", re.IGNORECASE
)
_MEMORY_LIMIT = re.compile(r"\b\d+(?:\.\d+)?\s?(?:Mi|Gi|MB|GB)\b")
_NOTE_LINE = re.compile(
    r"^\[[^\]]*\]\s+(?P<author>[^()]+?)\s+\((?P<kind>[a-z_]+)\):\s*(?P<body>.+)$"
)


@dataclass(slots=True)
class NoteRead:
    author: str
    kind: str
    body: str


@dataclass(slots=True)
class PromptFacts:
    """The incident fields the mock can see, read back out of the prompt."""

    title: str = ""
    service: str = ""
    status: str = ""
    description: str = ""
    notes: list[NoteRead] = field(default_factory=list)

    @property
    def text(self) -> str:
        return " ".join([self.description, *(note.body for note in self.notes)])


def read_prompt(prompt: str) -> PromptFacts:
    """Parse the rendered incident context back out of the prompt text."""
    facts = PromptFacts()
    description: list[str] = []
    in_description = False

    for raw in prompt.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("Title: "):
            facts.title = line.removeprefix("Title: ")
            in_description = False
        elif line.startswith("Current status: "):
            facts.status = line.removeprefix("Current status: ")
            in_description = False
        elif line.startswith("Service: "):
            service = line.removeprefix("Service: ")
            facts.service = "" if service == "unknown" else service
            in_description = False
        elif line == "Description:":
            in_description = True
        elif line.startswith("Timeline notes"):
            in_description = False
        elif match := _NOTE_LINE.match(line.removeprefix("- ")):
            facts.notes.append(
                NoteRead(
                    author=match.group("author").strip(),
                    kind=match.group("kind"),
                    body=match.group("body").strip(),
                )
            )
        elif in_description:
            description.append(line)

    facts.description = " ".join(description)
    return facts


def _clip(text: str, limit: int = 180) -> str:
    cleaned = " ".join(text.split())
    return cleaned if len(cleaned) <= limit else cleaned[: limit - 1].rstrip() + "…"


def _unique(values: list[str]) -> list[str]:
    seen: list[str] = []
    for value in values:
        if value not in seen:
            seen.append(value)
    return seen


def _status_label(facts: PromptFacts) -> str:
    return (facts.status or "unknown").replace("_", " ")


def _error_codes(text: str) -> list[str]:
    """HTTP-looking codes only: 400-599 with a status word nearby."""
    found = [*_CODE_AFTER_CONTEXT.findall(text), *_CODE_BEFORE_CONTEXT.findall(text)]
    return _unique(found)


def _reports_resolution(body: str) -> bool:
    """True only when a resolution word is not negated ("not resolved" is not)."""
    for match in _RESOLVED_IN_NOTE.finditer(body):
        # Look just before the word: "not resolved", "hasn't been resolved".
        prefix = body[max(0, match.start() - 24) : match.start()]
        if not _NEGATION.search(prefix):
            return True
    return False


def _status_sentence(facts: PromptFacts) -> str:
    status = _status_label(facts)
    if facts.status in _RESOLVED_STATUSES:
        return f"Status is {status}."
    if any(_reports_resolution(note.body) for note in facts.notes):
        return f"Status is {status}, and a note reports the incident was mitigated or resolved."
    return f"Status is {status}, so the incident is still ongoing and impact may be active."


def _notes_to_quote(facts: PromptFacts) -> list[NoteRead]:
    """Notes that carry the hard details (codes, limits), else the newest one."""
    flagged = [
        note
        for note in facts.notes
        if _error_codes(note.body) or _MEMORY_LIMIT.search(note.body)
    ]
    chosen = flagged[:2]
    if facts.notes and facts.notes[-1] not in chosen and len(chosen) < 2:
        chosen.append(facts.notes[-1])
    return chosen


def _evidence_sentences(facts: PromptFacts) -> list[str]:
    """Concrete findings quoted from the description and notes."""
    findings: list[str] = []
    codes = _error_codes(facts.text)
    limits = _unique(_MEMORY_LIMIT.findall(facts.text))
    if codes:
        findings.append("HTTP error codes " + ", ".join(codes))
    if limits:
        findings.append("memory limits " + ", ".join(limits))
    return findings


def summary_payload(prompt: str) -> dict[str, Any]:
    facts = read_prompt(prompt)
    component = facts.service or "the affected component"
    opening = _clip(facts.description, 220) or (
        f"No description was recorded for {facts.title or 'this incident'}."
    )
    findings = _evidence_sentences(facts)
    latest = facts.notes[-1] if facts.notes else None

    sentences = [f"{DEMO_LABEL}. No model was called; this reads the recorded fields of {component}. {opening}"]
    if findings:
        sentences.append("The data mentions " + " and ".join(findings) + ".")
    quoted = _notes_to_quote(facts)
    if quoted:
        bodies = " and ".join(f'"{_clip(note.body).rstrip(".")}"' for note in quoted)
        sentences.append(f"The timeline adds {bodies}.")
    sentences.append(_status_sentence(facts))

    key_points = [f"Component: {component}"]
    codes = _error_codes(facts.text)
    limits = _unique(_MEMORY_LIMIT.findall(facts.text))
    if codes:
        key_points.append("Error codes in the data: " + ", ".join(codes))
    if limits:
        key_points.append("Memory limits in the data: " + ", ".join(limits))
    if latest is not None:
        key_points.append(f"Latest note ({latest.author}): {_clip(latest.body, 120)}")
    key_points.append(f"Status at generation time: {_status_label(facts)}")
    key_points.append("Assembled offline: no LLM provider is configured for this deployment")

    return {"summary": " ".join(sentences), "key_points": key_points[:6]}


def root_cause_payload(prompt: str) -> dict[str, Any]:
    facts = read_prompt(prompt)
    component = facts.service or "the affected component"
    latest = facts.notes[-1] if facts.notes else None
    codes = _error_codes(facts.text)
    limits = _unique(_MEMORY_LIMIT.findall(facts.text))

    if latest is not None:
        cause = f'the latest note — {latest.author} writes "{_clip(latest.body).rstrip(".")}"'
    else:
        cause = "the description, since no timeline notes were recorded"

    likely_cause = (
        f"{DEMO_LABEL}. No model analysed this incident, so treat the following as a reading of "
        f"the recorded evidence for {component}, not an inferred cause. The strongest signal is "
        f"{cause}."
    )

    evidence = [f"Component recorded on the incident: {component}"]
    for finding in _evidence_sentences(facts):
        evidence.append(finding + " appear in the description or notes")
    for note in facts.notes[-3:]:
        evidence.append(f'Note ({note.author}, {note.kind}): "{_clip(note.body, 160)}"')
    evidence.append(_status_sentence(facts))

    next_steps = []
    if codes:
        next_steps.append(f"Pull the gateway logs for the {', '.join(codes)} responses in this window")
    if limits:
        next_steps.append(f"Confirm whether the {', '.join(limits)} memory limits changed the failure rate")
    next_steps.append("Add the failing request IDs and timestamps to the incident timeline")
    next_steps.append("Configure LLM_PROVIDER (anthropic, openai or bedrock) with an API key and regenerate for a real analysis")

    return {
        "likely_cause": likely_cause,
        "confidence": 0.0,
        "evidence": evidence,
        "next_steps": next_steps,
    }
