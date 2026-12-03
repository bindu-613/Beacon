from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime

from app.models.enums import InsightKind

TRUNCATION_MARKER = " …[truncated]"

SUMMARY_SYSTEM = (
    "You are an incident response analyst writing for an engineering audience. "
    "Summarise the incident from the supplied data only: what broke, who was affected, "
    "and where it stands now. Do not invent facts. "
    "Reply with a single JSON object and nothing else, exactly matching: "
    '{"summary": string (2-4 sentences), "key_points": array of 3-6 short strings}. '
    "TASK: summary"
)

ROOT_CAUSE_SYSTEM = (
    "You are a senior site reliability engineer performing root cause analysis. "
    "Use only the evidence in the supplied incident data. If the data is thin, say so "
    "and lower the confidence instead of guessing. "
    "Reply with a single JSON object and nothing else, exactly matching: "
    '{"likely_cause": string, "confidence": number between 0 and 1, '
    '"evidence": array of short strings quoting or paraphrasing the data, '
    '"next_steps": array of 2-5 concrete follow-up actions}. '
    "TASK: root_cause"
)

_SYSTEM_PROMPTS = {
    InsightKind.summary: SUMMARY_SYSTEM,
    InsightKind.root_cause: ROOT_CAUSE_SYSTEM,
}


@dataclass(slots=True)
class PromptContext:
    """Everything the model is allowed to see about one incident."""

    title: str
    severity: str
    status: str
    service: str | None
    reporter: str
    assignee: str | None
    started_at: datetime | None
    resolved_at: datetime | None
    description: str | None
    notes: Sequence[str] = field(default_factory=tuple)
    notes_truncated: bool = False


def truncate(text: str, limit: int) -> str:
    """Hard-cut ``text`` to ``limit`` characters, marking that it was shortened."""
    cleaned = " ".join(text.split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: max(limit - len(TRUNCATION_MARKER), 0)].rstrip() + TRUNCATION_MARKER


def _render_context(context: PromptContext) -> str:
    lines = [
        f"Title: {context.title}",
        f"Severity: {context.severity}",
        f"Status: {context.status}",
        f"Service: {context.service or 'unknown'}",
        f"Reporter: {context.reporter}",
        f"Assignee: {context.assignee or 'unassigned'}",
        f"Started: {context.started_at.isoformat() if context.started_at else 'unknown'}",
        f"Resolved: {context.resolved_at.isoformat() if context.resolved_at else 'not resolved'}",
        "",
        "Description:",
        context.description or "(none provided)",
        "",
        "Timeline notes (oldest first):",
    ]

    if context.notes:
        lines.extend(f"- {note}" for note in context.notes)
    else:
        lines.append("- (no notes recorded)")

    if context.notes_truncated:
        lines.append("")
        lines.append(
            "Note: the timeline was truncated to fit the context budget; "
            "older or very long notes may be shortened."
        )

    return "\n".join(lines)


def build_prompt(kind: InsightKind, context: PromptContext) -> tuple[str, str]:
    """Return ``(system, prompt)`` for the requested insight kind."""
    system = _SYSTEM_PROMPTS[kind]
    instruction = (
        "Write the incident summary."
        if kind is InsightKind.summary
        else "Perform the root cause analysis."
    )
    prompt = f"{instruction}\n\n{_render_context(context)}"
    return system, prompt
