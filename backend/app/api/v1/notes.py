from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.api.deps import Pagination
from app.db.session import get_db
from app.schemas.common import Page
from app.schemas.incident_note import NoteCreate, NoteRead, NoteUpdate
from app.services import note_service

router = APIRouter(prefix="/incidents/{incident_id}/notes", tags=["notes"])


@router.get("", response_model=Page[NoteRead], summary="List notes for an incident")
def list_notes(
    incident_id: UUID,
    db: Session = Depends(get_db),
    pagination: Pagination = Depends(),
) -> Page[NoteRead]:
    items, total = note_service.list_notes(
        db, incident_id, limit=pagination.limit, offset=pagination.offset
    )
    return Page[NoteRead](
        items=[NoteRead.model_validate(item) for item in items],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.post(
    "",
    response_model=NoteRead,
    status_code=status.HTTP_201_CREATED,
    summary="Add a note to an incident",
)
def create_note(
    incident_id: UUID, payload: NoteCreate, db: Session = Depends(get_db)
) -> NoteRead:
    note = note_service.create_note(db, incident_id, payload)
    return NoteRead.model_validate(note)


@router.patch(
    "/{note_id}", response_model=NoteRead, summary="Update a note"
)
def update_note(
    incident_id: UUID,
    note_id: UUID,
    payload: NoteUpdate,
    db: Session = Depends(get_db),
) -> NoteRead:
    note = note_service.update_note(db, incident_id, note_id, payload)
    return NoteRead.model_validate(note)


@router.delete(
    "/{note_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Delete a note"
)
def delete_note(
    incident_id: UUID, note_id: UUID, db: Session = Depends(get_db)
) -> Response:
    note_service.delete_note(db, incident_id, note_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
