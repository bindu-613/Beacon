"""The response shapes clients depend on, written independently of app.schemas.

extra="forbid" makes a new, renamed or dropped field fail the contract instead
of slipping through, which is the point of testing the API from outside.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

Severity = Literal["sev1", "sev2", "sev3", "sev4"]
Status = Literal["open", "in_progress", "mitigated", "resolved", "closed"]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=False)


class Incident(Contract):
    id: UUID
    title: str
    description: str | None
    severity: Severity
    status: Status
    service: str | None
    reporter: str
    assignee: str | None
    started_at: datetime
    resolved_at: datetime | None
    created_at: datetime
    updated_at: datetime


class Note(Contract):
    id: UUID
    incident_id: UUID
    author: str
    body: str
    note_type: Literal["update", "comment", "system"]
    created_at: datetime
    updated_at: datetime


class IncidentDetail(Incident):
    notes: list[Note]


class IncidentPage(Contract):
    items: list[Incident]
    total: int
    limit: int
    offset: int


class NotePage(Contract):
    items: list[Note]
    total: int
    limit: int
    offset: int


class Insight(Contract):
    id: UUID
    incident_id: UUID
    kind: Literal["summary", "root_cause"]
    status: Literal["pending", "ready", "failed"]
    content: str | None
    payload: dict[str, Any] | None
    model: str | None
    error: str | None
    created_at: datetime
    updated_at: datetime


class Stats(Contract):
    total: int
    by_status: dict[Status, int]
    by_severity: dict[Severity, int]


class Health(Contract):
    status: Literal["ok"]
    database: Literal["ok"]
    environment: str
    version: str
    ai_mode: Literal["demo", "live"]
    llm_provider: str


class ValidationIssue(Contract):
    type: str | None
    loc: list[str]
    msg: str | None


class ErrorBody(Contract):
    detail: str | list[ValidationIssue]
    code: str
    request_id: str


def assert_error(response: Any, status: int, code: str) -> ErrorBody:
    """An error has the documented body, and its request ID matches the header."""
    assert response.status_code == status, response.text
    body = ErrorBody.model_validate(response.json())
    assert body.code == code
    assert body.request_id
    assert response.headers["x-request-id"] == body.request_id
    return body
