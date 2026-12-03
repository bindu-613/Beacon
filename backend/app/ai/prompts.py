from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime

from app.models.enums import InsightKind

TRUNCATION_MARKER = " …[truncated]"

SHARED_RULES = (
    "Grounding rules (apply to every sentence you write):\n"
    "1. Use only the incident data below. Quote or paraphrase its concrete details: components, "
    "endpoints, error messages and codes, deploy or change identifiers, job/index/query names, "
    "tenant or region names, and the workarounds responders actually applied.\n"
    "2. Never invent a fact, cause, owner, timeline or outcome that the data does not state.\n"
    "3. Mirror the current status exactly. Use the words 'mitigated' or 'resolved' only when the "
    "status below is mitigated/resolved/closed or a note explicitly says so; when the status is "
    "open or in_progress, describe the incident as ongoing and say impact may still be active.\n"
    "4. Separate workarounds (temporary measures that stopped the bleeding) from permanent fixes "
    "(merged, deployed or scheduled). If only a workaround is recorded, state that the permanent "
    "fix is unknown.\n"
    "5. If a detail needed for the answer is missing from the data, say it is unknown instead of "
    "guessing. Never fill gaps with plausible-sounding specifics."
)

SUMMARY_SYSTEM = (
    "You are an incident response analyst writing for the engineering team that owns the service.\n"
    f"{SHARED_RULES}\n"
    "Write a summary that names what broke, the specific component and error involved, who or what "
    "was affected, what responders did (workaround versus permanent fix), and where the incident "
    "stands right now.\n"
    "Reply with a single JSON object and nothing else, exactly matching: "
    '{"summary": string (2-4 sentences), "key_points": array of 3-6 short strings}. '
    "Each key point must cite a concrete detail from the data, not a generic observation. "
    "TASK: summary"
)

ROOT_CAUSE_SYSTEM = (
    "You are a senior site reliability engineer performing root cause analysis.\n"
    f"{SHARED_RULES}\n"
    "Identify the most likely cause from the evidence in the data, and show the reasoning: which "
    "specific log lines, error codes, queries, deploys or configuration changes support it. "
    "If several causes fit, name the leading one and note the alternatives as unconfirmed. "
    "Set confidence low (below 0.5) when the evidence is thin, and say what evidence is missing. "
    "In next_steps, separate the immediate workaround from the permanent fix, and add the "
    "investigation needed to confirm the cause.\n"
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
        f"Current status: {context.status}",
        f"Service: {context.service or 'unknown'}",
        f"Reporter: {context.reporter}",
        f"Assignee: {context.assignee or 'unassigned'}",
        f"Started: {context.started_at.isoformat() if context.started_at else 'unknown'}",
        f"Resolved: {context.resolved_at.isoformat() if context.resolved_at else 'not resolved'}",
        "",
        "Description:",
        context.description or "(none provided — treat missing detail as unknown)",
        "",
        f"Timeline notes (oldest first, {len(context.notes)} included):",
    ]

    if context.notes:
        lines.extend(f"- {note}" for note in context.notes)
    else:
        lines.append("- (no notes recorded — treat missing detail as unknown)")

    if context.notes_truncated:
        lines.append("")
        lines.append(
            "Note: the timeline was truncated to fit the context budget; older or very long "
            "notes may be shortened. Do not infer what was cut."
        )

    return "\n".join(lines)


def build_prompt(kind: InsightKind, context: PromptContext) -> tuple[str, str]:
    """Return ``(system, prompt)`` for the requested insight kind."""
    system = _SYSTEM_PROMPTS[kind]
    instruction = (
        "Write the incident summary, naming the concrete details from the data below."
        if kind is InsightKind.summary
        else "Perform the root cause analysis on the data below, citing specific evidence."
    )
    prompt = f"{instruction}\n\n{_render_context(context)}"
    return system, prompt
