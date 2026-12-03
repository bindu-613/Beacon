from __future__ import annotations

import uuid
from typing import Any

from pydantic import Field, model_validator

from app.models.enums import InsightKind, InsightStatus
from app.schemas.common import APIModel, UTCDateTime


class SummaryPayload(APIModel):
    """Shape the model must return for ``kind=summary``."""

    summary: str = Field(min_length=1, max_length=4000)
    key_points: list[str] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def _clean_points(self) -> "SummaryPayload":
        self.key_points = [point.strip() for point in self.key_points if point.strip()]
        return self


class RootCausePayload(APIModel):
    """Shape the model must return for ``kind=root_cause`` (next steps live here)."""

    likely_cause: str = Field(min_length=1, max_length=2000)
    confidence: float = Field(ge=0.0, le=1.0)
    evidence: list[str] = Field(default_factory=list, max_length=20)
    next_steps: list[str] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def _clean_lists(self) -> "RootCausePayload":
        self.evidence = [item.strip() for item in self.evidence if item.strip()]
        self.next_steps = [item.strip() for item in self.next_steps if item.strip()]
        return self


class InsightCreate(APIModel):
    kind: InsightKind


class InsightRead(APIModel):
    id: uuid.UUID
    incident_id: uuid.UUID
    kind: InsightKind
    status: InsightStatus
    content: str | None
    payload: dict[str, Any] | None
    model: str | None
    error: str | None
    created_at: UTCDateTime
    updated_at: UTCDateTime
