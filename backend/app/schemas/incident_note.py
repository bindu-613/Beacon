from __future__ import annotations

import uuid

from pydantic import Field

from app.models.enums import NoteType
from app.schemas.common import APIModel, InputModel, UTCDateTime


class NoteCreate(InputModel):
    body: str = Field(min_length=1, max_length=20000)
    author: str = Field(min_length=1, max_length=120)
    note_type: NoteType = NoteType.comment


class NoteUpdate(InputModel):
    body: str | None = Field(default=None, min_length=1, max_length=20000)
    note_type: NoteType | None = None


class NoteRead(APIModel):
    id: uuid.UUID
    incident_id: uuid.UUID
    author: str
    body: str
    note_type: NoteType
    created_at: UTCDateTime
    updated_at: UTCDateTime
