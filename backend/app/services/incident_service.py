from __future__ import annotations

from datetime import datetime, timedelta
from typing import Literal, TypedDict
from uuid import UUID

from sqlalchemy import Select, func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.core.errors import AppError
from app.core.timeutils import to_utc, utcnow
from app.models.enums import IncidentStatus, Severity
from app.models.incident import Incident
from app.schemas.incident import IncidentCreate, IncidentUpdate

SortField = Literal["created_at", "updated_at", "severity", "started_at"]
SortOrder = Literal["asc", "desc"]

RESOLVED_STATUSES = {IncidentStatus.resolved.value, IncidentStatus.closed.value}

#: Fields that must never be set to null by a PATCH.
_NON_NULLABLE_FIELDS = {"title", "reporter", "severity", "status", "started_at"}

#: A started_at this far ahead of now is a typo, not a scheduled incident.
_STARTED_AT_FUTURE_TOLERANCE = timedelta(minutes=5)

_SORT_COLUMNS = {
    "created_at": Incident.created_at,
    "updated_at": Incident.updated_at,
    "severity": Incident.severity,
    "started_at": Incident.started_at,
}


def get_incident(db: Session, incident_id: UUID, *, with_notes: bool = False) -> Incident:
    """Load one incident, fetching notes only when the caller needs them."""
    if with_notes:
        incident = db.scalar(
            select(Incident)
            .where(Incident.id == incident_id)
            .options(selectinload(Incident.notes))
        )
    else:
        incident = db.get(Incident, incident_id)
    if incident is None:
        raise AppError(404, f"Incident {incident_id} not found", code="incident_not_found")
    return incident


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _apply_filters(
    stmt: Select[tuple[Incident]],
    *,
    status: IncidentStatus | None,
    severity: Severity | None,
    service: str | None,
    assignee: str | None,
    q: str | None,
    created_from: datetime | None,
    created_to: datetime | None,
) -> Select[tuple[Incident]]:
    if status is not None:
        stmt = stmt.where(Incident.status == status.value)
    if severity is not None:
        stmt = stmt.where(Incident.severity == severity.value)
    if service is not None:
        stmt = stmt.where(Incident.service == service)
    if assignee is not None:
        stmt = stmt.where(Incident.assignee == assignee)
    if q:
        pattern = f"%{_escape_like(q)}%"
        stmt = stmt.where(
            or_(
                Incident.title.ilike(pattern, escape="\\"),
                Incident.description.ilike(pattern, escape="\\"),
            )
        )
    if created_from is not None:
        stmt = stmt.where(Incident.created_at >= to_utc(created_from))
    if created_to is not None:
        stmt = stmt.where(Incident.created_at <= to_utc(created_to))
    return stmt


def build_list_queries(
    *,
    status: IncidentStatus | None = None,
    severity: Severity | None = None,
    service: str | None = None,
    assignee: str | None = None,
    q: str | None = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
    sort: SortField = "created_at",
    order: SortOrder = "desc",
    limit: int = 25,
    offset: int = 0,
) -> tuple[Select[tuple[int]], Select[tuple[Incident]]]:
    """The count query and the page query behind ``GET /incidents``.

    Separate from :func:`list_incidents` so the performance scripts can
    EXPLAIN exactly the SQL the API runs.
    """
    stmt = _apply_filters(
        select(Incident),
        status=status,
        severity=severity,
        service=service,
        assignee=assignee,
        q=q,
        created_from=created_from,
        created_to=created_to,
    )
    count = select(func.count()).select_from(stmt.order_by(None).subquery())

    column = _SORT_COLUMNS[sort]
    page = stmt.order_by(
        column.asc() if order == "asc" else column.desc(),
        Incident.id.asc(),
    )
    return count, page.limit(limit).offset(offset)


def list_incidents(
    db: Session,
    *,
    status: IncidentStatus | None = None,
    severity: Severity | None = None,
    service: str | None = None,
    assignee: str | None = None,
    q: str | None = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
    sort: SortField = "created_at",
    order: SortOrder = "desc",
    limit: int = 25,
    offset: int = 0,
) -> tuple[list[Incident], int]:
    count, page = build_list_queries(
        status=status,
        severity=severity,
        service=service,
        assignee=assignee,
        q=q,
        created_from=created_from,
        created_to=created_to,
        sort=sort,
        order=order,
        limit=limit,
        offset=offset,
    )
    total = db.scalar(count) or 0
    items = list(db.scalars(page).all())
    return items, int(total)


def create_incident(db: Session, payload: IncidentCreate) -> Incident:
    data = payload.model_dump()
    started_at = data.get("started_at")
    data["started_at"] = to_utc(started_at) if started_at else utcnow()

    incident = Incident(**data)
    _sync_resolved_at(incident)
    db.add(incident)
    db.commit()
    db.refresh(incident)
    return incident


def update_incident(db: Session, incident: Incident, payload: IncidentUpdate) -> Incident:
    data = payload.model_dump(exclude_unset=True)

    for field, value in data.items():
        if value is None and field in _NON_NULLABLE_FIELDS:
            raise AppError(422, f"Field '{field}' cannot be null", code="invalid_field")
    if data.get("started_at") is not None:
        data["started_at"] = to_utc(data["started_at"])

    # Validate before touching the instance, so a rejected patch leaves it clean.
    _validate_timeline(incident, data.get("started_at"))

    for field, value in data.items():
        setattr(incident, field, value)
    if "status" in data:
        _sync_resolved_at(incident)

    db.commit()
    db.refresh(incident)
    return incident


def _validate_timeline(incident: Incident, started_at: datetime | None) -> None:
    """Reject timelines the database CHECK constraint would otherwise refuse.

    ``started_at`` may be slightly in the future (clock skew between the
    reporter's machine and ours), but not minutes of it, and never after the
    recorded resolution.
    """
    if started_at is None:
        return

    now = utcnow()
    if started_at > now + _STARTED_AT_FUTURE_TOLERANCE:
        raise AppError(
            422,
            "started_at cannot be more than 5 minutes in the future",
            code="invalid_started_at",
        )

    resolved_at = incident.resolved_at
    if resolved_at is not None and started_at > to_utc(resolved_at):
        raise AppError(
            422,
            "started_at cannot be later than resolved_at",
            code="invalid_time_range",
        )


def delete_incident(db: Session, incident: Incident) -> None:
    db.delete(incident)
    db.commit()


class Stats(TypedDict):
    total: int
    by_status: dict[str, int]
    by_severity: dict[str, int]


def get_stats(db: Session) -> Stats:
    by_status = {member.value: 0 for member in IncidentStatus}
    for value, count in db.execute(
        select(Incident.status, func.count()).group_by(Incident.status)
    ):
        by_status[value] = int(count)

    by_severity = {member.value: 0 for member in Severity}
    for value, count in db.execute(
        select(Incident.severity, func.count()).group_by(Incident.severity)
    ):
        by_severity[value] = int(count)

    return {
        "total": sum(by_status.values()),
        "by_status": by_status,
        "by_severity": by_severity,
    }


def _sync_resolved_at(incident: Incident) -> None:
    """Keep ``resolved_at`` consistent with the status."""
    if incident.status in RESOLVED_STATUSES:
        if incident.resolved_at is None:
            incident.resolved_at = max(utcnow(), to_utc(incident.started_at))
    else:
        incident.resolved_at = None
