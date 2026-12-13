from __future__ import annotations

import json
import logging
from datetime import timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.ai.base import LLMError, LLMProvider, LLMResponse
from app.ai.client import complete_with_retry
from app.ai.prompts import TRUNCATION_MARKER, PromptContext, build_prompt, truncate
from app.core.config import Settings, get_settings
from app.core.errors import AppError
from app.core.timeutils import to_utc, utcnow
from app.models.ai_insight import AIInsight
from app.models.enums import InsightKind, InsightStatus
from app.models.incident import Incident
from app.schemas.ai_insight import RootCausePayload, SummaryPayload
from app.services.incident_service import get_incident

logger = logging.getLogger("incident_tracker.insights")

_PAYLOAD_MODELS: dict[InsightKind, type[SummaryPayload] | type[RootCausePayload]] = {
    InsightKind.summary: SummaryPayload,
    InsightKind.root_cause: RootCausePayload,
}


def list_insights(db: Session, incident_id: UUID) -> list[AIInsight]:
    get_incident(db, incident_id)
    return list(
        db.scalars(
            select(AIInsight)
            .where(AIInsight.incident_id == incident_id)
            .order_by(AIInsight.kind.asc())
        ).all()
    )


def get_insight(db: Session, incident_id: UUID, insight_id: UUID) -> AIInsight:
    insight = db.get(AIInsight, insight_id)
    if insight is None or insight.incident_id != incident_id:
        raise AppError(
            404,
            f"Insight {insight_id} not found for incident {incident_id}",
            code="insight_not_found",
        )
    return insight


def delete_insight(db: Session, incident_id: UUID, insight_id: UUID) -> None:
    insight = get_insight(db, incident_id, insight_id)
    db.delete(insight)
    db.commit()


def extract_json(text: str) -> dict[str, Any]:
    """Pull the first JSON object out of a model reply (tolerates code fences)."""
    candidate = text.strip()
    if candidate.startswith("```"):
        candidate = candidate.split("```")[1] if "```" in candidate[3:] else candidate[3:]
        candidate = candidate.removeprefix("json").strip()

    start = candidate.find("{")
    end = candidate.rfind("}")
    if start == -1 or end <= start:
        raise LLMError("model reply contained no JSON object")

    try:
        parsed = json.loads(candidate[start : end + 1])
    except json.JSONDecodeError as exc:
        raise LLMError("model reply was not valid JSON") from exc

    if not isinstance(parsed, dict):
        raise LLMError("model reply was not a JSON object")
    return parsed


def parse_payload(kind: InsightKind, text: str) -> dict[str, Any]:
    """Validate the model reply against the payload schema for ``kind``."""
    model = _PAYLOAD_MODELS[kind]
    payload = extract_json(text)
    try:
        validated = model.model_validate(payload)
    except Exception as exc:
        raise LLMError(f"model reply did not match the {kind.value} schema") from exc
    return validated.model_dump()


def _incident_notes(db: Session, incident: Incident, settings: Settings) -> tuple[list[str], bool]:
    """Newest notes first, each truncated, within a combined character budget.

    The whole rendered line counts against the budget, prefix included, and a
    note that exactly fills the remaining budget is kept: only a note that does
    not fit is shortened, and only when there is room for the truncation marker.
    """
    notes = sorted(incident.notes, key=lambda note: note.created_at)[-settings.llm_max_notes :]
    truncated = len(incident.notes) > len(notes)

    rendered: list[str] = []
    budget = settings.llm_max_context_chars
    for note in notes:
        prefix = f"[{note.created_at.isoformat()}] {note.author} ({note.note_type}): "
        available = budget - len(prefix)
        if available <= 0:
            truncated = True
            break

        body = truncate(note.body, settings.llm_max_note_chars)
        if len(body) > available:
            if available <= len(TRUNCATION_MARKER):
                truncated = True
                break
            body = truncate(note.body, available)
            truncated = True

        line = f"{prefix}{body}"
        budget -= len(line)
        rendered.append(line)

    return rendered, truncated


def build_context(
    db: Session, incident: Incident, settings: Settings
) -> tuple[PromptContext, dict[str, int | bool]]:
    notes, notes_truncated = _incident_notes(db, incident, settings)
    description = incident.description
    if description and len(description) > settings.llm_max_context_chars:
        description = truncate(description, settings.llm_max_context_chars)
        notes_truncated = True

    context = PromptContext(
        title=incident.title,
        severity=incident.severity,
        status=incident.status,
        service=incident.service,
        reporter=incident.reporter,
        assignee=incident.assignee,
        started_at=incident.started_at,
        resolved_at=incident.resolved_at,
        description=description,
        notes=notes,
        notes_truncated=notes_truncated,
    )
    stats: dict[str, int | bool] = {
        "notes_used": len(notes),
        "notes_truncated": notes_truncated,
    }
    return context, stats


def stale_pending_after(settings: Settings) -> timedelta:
    """How long a pending row may sit before it is treated as abandoned.

    A generation is bounded by one timeout per attempt plus the retry budget, so
    anything older than that plus a 30 second cushion cannot still be running.
    """
    return timedelta(
        seconds=settings.llm_timeout_seconds * (settings.llm_max_retries + 1) + 30
    )


def _is_stale_pending(row: AIInsight, settings: Settings) -> bool:
    if row.status != InsightStatus.pending.value or row.updated_at is None:
        return False
    age = utcnow() - to_utc(row.updated_at)
    return age > stale_pending_after(settings)


def _ensure_claimable(row: AIInsight, kind: InsightKind, settings: Settings) -> None:
    """Refuse to join a generation that is still running; take over abandoned ones."""
    if row.status != InsightStatus.pending.value:
        return
    if _is_stale_pending(row, settings):
        logger.warning(
            "taking over a stale pending insight",
            extra={
                "event": "insight_stale_takeover",
                "incident_id": str(row.incident_id),
                "insight_kind": kind.value,
                "insight_id": str(row.id),
                "updated_at": row.updated_at.isoformat(),
            },
        )
        return
    raise AppError(
        409,
        f"A '{kind.value}' insight for this incident is already being generated",
        code="insight_pending",
    )


def _load_row(db: Session, incident_id: UUID, kind: InsightKind) -> AIInsight | None:
    return db.scalar(
        select(AIInsight).where(
            AIInsight.incident_id == incident_id, AIInsight.kind == kind.value
        )
    )


def _insert_row(db: Session, incident_id: UUID, kind: InsightKind) -> AIInsight:
    """Insert the first row for ``(incident, kind)``, committed on its own.

    Split out so a concurrent insert can be recognised as an ``IntegrityError``
    and reconciled by reloading the row the other request created.
    """
    row = AIInsight(incident_id=incident_id, kind=kind.value)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _claim_row(
    db: Session, incident_id: UUID, kind: InsightKind, settings: Settings
) -> tuple[AIInsight, bool]:
    """Get or create the row for ``(incident, kind)`` for this generation."""
    row = _load_row(db, incident_id, kind)
    if row is not None:
        _ensure_claimable(row, kind, settings)
        return row, False

    try:
        return _insert_row(db, incident_id, kind), True
    except IntegrityError:
        # Two first requests raced; the slower insert lost. Use the committed row.
        db.rollback()
        existing = _load_row(db, incident_id, kind)
        if existing is None:
            raise AppError(
                409,
                f"Another request is creating the '{kind.value}' insight; retry",
                code="insight_conflict",
            ) from None
        logger.warning(
            "concurrent insight insert reconciled",
            extra={
                "event": "insight_insert_conflict",
                "incident_id": str(incident_id),
                "insight_kind": kind.value,
            },
        )
        _ensure_claimable(existing, kind, settings)
        return existing, False


def generate_insight(
    db: Session,
    incident: Incident,
    kind: InsightKind,
    provider: LLMProvider,
    *,
    settings: Settings | None = None,
) -> tuple[AIInsight, bool]:
    """Generate (or regenerate) the single insight row for ``kind``.

    Returns the row and whether it was newly created (so the API can answer
    201 for a create and 200 for a regeneration).
    """
    settings = settings or get_settings()

    row, created = _claim_row(db, incident.id, kind, settings)

    row.status = InsightStatus.pending.value
    row.error = None
    db.commit()
    db.refresh(row)

    context, stats = build_context(db, incident, settings)
    system, prompt = build_prompt(kind, context)
    extra = {
        "insight_kind": kind.value,
        "incident_id": str(incident.id),
        **stats,
        "prompt_chars": len(prompt),
    }

    parsed: dict[str, Any] = {}

    def _validate(reply: LLMResponse) -> None:
        parsed.clear()
        parsed.update(parse_payload(kind, reply.text))

    try:
        response = complete_with_retry(
            provider,
            system=system,
            prompt=prompt,
            max_tokens=settings.llm_max_output_tokens,
            settings=settings,
            extra=extra,
            parse=_validate,
        )
    except LLMError as exc:
        row.status = InsightStatus.failed.value
        row.error = str(exc)[:1000]
        db.commit()
        db.refresh(row)
        logger.warning(
            "insight generation failed",
            extra={
                "event": "insight_failed",
                "incident_id": str(incident.id),
                "insight_kind": kind.value,
                "provider": provider.name,
                "error": str(exc)[:300],
            },
        )
        raise AppError(
            502,
            "AI insight generation failed; the failure was recorded on the insight",
            code="insight_generation_failed",
        ) from exc

    row.status = InsightStatus.ready.value
    row.content = response.text
    row.payload = dict(parsed)
    row.model = response.model
    row.error = None
    db.commit()
    db.refresh(row)
    return row, created
