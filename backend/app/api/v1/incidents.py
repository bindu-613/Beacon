from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from app.api.deps import Pagination
from app.db.session import get_db
from app.models.enums import IncidentStatus, Severity
from app.schemas.common import Page
from app.schemas.incident import (
    IncidentCreate,
    IncidentDetail,
    IncidentRead,
    IncidentStats,
    IncidentUpdate,
)
from app.schemas.incident_note import NoteRead
from app.services import incident_service

router = APIRouter(prefix="/incidents", tags=["incidents"])


# Declared before /{incident_id} so "stats" is never parsed as a UUID.
@router.get("/stats", response_model=IncidentStats, summary="Aggregate incident counts")
def read_incident_stats(db: Session = Depends(get_db)) -> IncidentStats:
    return IncidentStats(**incident_service.get_stats(db))


@router.get("", response_model=Page[IncidentRead], summary="List incidents")
def list_incidents(
    db: Session = Depends(get_db),
    pagination: Pagination = Depends(),
    status_filter: IncidentStatus | None = Query(default=None, alias="status"),
    severity: Severity | None = Query(default=None),
    service: str | None = Query(default=None, max_length=100),
    assignee: str | None = Query(default=None, max_length=120),
    q: str | None = Query(
        default=None,
        max_length=200,
        description="Case-insensitive search in title and description",
    ),
    created_from: datetime | None = Query(default=None),
    created_to: datetime | None = Query(default=None),
    sort: incident_service.SortField = Query(default="created_at"),
    order: incident_service.SortOrder = Query(default="desc"),
) -> Page[IncidentRead]:
    items, total = incident_service.list_incidents(
        db,
        status=status_filter,
        severity=severity,
        service=service,
        assignee=assignee,
        q=q,
        created_from=created_from,
        created_to=created_to,
        sort=sort,
        order=order,
        limit=pagination.limit,
        offset=pagination.offset,
    )
    return Page[IncidentRead](
        items=[IncidentRead.model_validate(item) for item in items],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.post(
    "",
    response_model=IncidentRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create an incident",
)
def create_incident(
    payload: IncidentCreate, db: Session = Depends(get_db)
) -> IncidentRead:
    incident = incident_service.create_incident(db, payload)
    return IncidentRead.model_validate(incident)


@router.get("/{incident_id}", response_model=IncidentDetail, summary="Get one incident")
def get_incident(
    incident_id: UUID,
    include: Literal["notes"] | None = Query(
        default=None, description="Set to 'notes' to embed the incident notes"
    ),
    db: Session = Depends(get_db),
) -> IncidentDetail:
    wants_notes = include == "notes"
    incident = incident_service.get_incident(db, incident_id, with_notes=wants_notes)
    # Build from IncidentRead so the notes collection is never touched unless it
    # was eagerly loaded (touching it would trigger the lazy load we just avoided).
    detail = IncidentDetail(**IncidentRead.model_validate(incident).model_dump())
    if wants_notes:
        detail.notes = [NoteRead.model_validate(note) for note in incident.notes]
    return detail


@router.patch("/{incident_id}", response_model=IncidentRead, summary="Update an incident")
def update_incident(
    incident_id: UUID, payload: IncidentUpdate, db: Session = Depends(get_db)
) -> IncidentRead:
    incident = incident_service.get_incident(db, incident_id)
    updated = incident_service.update_incident(db, incident, payload)
    return IncidentRead.model_validate(updated)


@router.delete(
    "/{incident_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete an incident and its notes",
)
def delete_incident(incident_id: UUID, db: Session = Depends(get_db)) -> Response:
    incident = incident_service.get_incident(db, incident_id)
    incident_service.delete_incident(db, incident)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
