from __future__ import annotations

import uuid

from pydantic import Field

from app.models.enums import IncidentStatus, Severity
from app.schemas.common import APIModel, InputModel, UTCDateTime
from app.schemas.incident_note import NoteRead


class IncidentCreate(InputModel):
    title: str = Field(min_length=3, max_length=200)
    description: str | None = Field(default=None, max_length=20000)
    severity: Severity = Severity.sev3
    status: IncidentStatus = IncidentStatus.open
    service: str | None = Field(default=None, max_length=100)
    reporter: str = Field(min_length=1, max_length=120)
    assignee: str | None = Field(default=None, max_length=120)
    started_at: UTCDateTime | None = None


class IncidentUpdate(InputModel):
    title: str | None = Field(default=None, min_length=3, max_length=200)
    description: str | None = Field(default=None, max_length=20000)
    severity: Severity | None = None
    status: IncidentStatus | None = None
    service: str | None = Field(default=None, max_length=100)
    reporter: str | None = Field(default=None, min_length=1, max_length=120)
    assignee: str | None = Field(default=None, max_length=120)
    started_at: UTCDateTime | None = None


class IncidentRead(APIModel):
    id: uuid.UUID
    title: str
    description: str | None
    severity: Severity
    status: IncidentStatus
    service: str | None
    reporter: str
    assignee: str | None
    started_at: UTCDateTime
    resolved_at: UTCDateTime | None
    created_at: UTCDateTime
    updated_at: UTCDateTime


class IncidentDetail(IncidentRead):
    notes: list[NoteRead] = Field(default_factory=list)


class IncidentStats(APIModel):
    total: int
    by_status: dict[str, int]
    by_severity: dict[str, int]
