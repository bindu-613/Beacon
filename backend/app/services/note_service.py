from __future__ import annotations

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.core.timeutils import utcnow
from app.models.incident_note import IncidentNote
from app.schemas.incident_note import NoteCreate, NoteUpdate
from app.services.incident_service import get_incident


def _get_note(db: Session, incident_id: UUID, note_id: UUID) -> IncidentNote:
    note = db.get(IncidentNote, note_id)
    if note is None or note.incident_id != incident_id:
        raise AppError(
            404,
            f"Note {note_id} not found for incident {incident_id}",
            code="note_not_found",
        )
    return note


def list_notes(
    db: Session, incident_id: UUID, *, limit: int = 25, offset: int = 0
) -> tuple[list[IncidentNote], int]:
    get_incident(db, incident_id)

    stmt = select(IncidentNote).where(IncidentNote.incident_id == incident_id)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    items = list(
        db.scalars(
            stmt.order_by(IncidentNote.created_at.asc(), IncidentNote.id.asc())
            .limit(limit)
            .offset(offset)
        ).all()
    )
    return items, int(total)


def create_note(db: Session, incident_id: UUID, payload: NoteCreate) -> IncidentNote:
    incident = get_incident(db, incident_id)

    note = IncidentNote(incident_id=incident.id, **payload.model_dump())
    db.add(note)
    # Adding a note is activity on the incident, so bump its updated_at.
    incident.updated_at = utcnow()

    db.commit()
    db.refresh(note)
    return note


def update_note(
    db: Session, incident_id: UUID, note_id: UUID, payload: NoteUpdate
) -> IncidentNote:
    incident = get_incident(db, incident_id)
    note = _get_note(db, incident_id, note_id)

    for field, value in payload.model_dump(exclude_unset=True).items():
        if value is not None:
            setattr(note, field, value)

    # Editing a note is activity on the incident too.
    incident.updated_at = utcnow()

    db.commit()
    db.refresh(note)
    return note


def delete_note(db: Session, incident_id: UUID, note_id: UUID) -> None:
    incident = get_incident(db, incident_id)
    note = _get_note(db, incident_id, note_id)
    db.delete(note)
    # Removing a note changes the incident timeline, so bump the parent as well.
    incident.updated_at = utcnow()
    db.commit()
