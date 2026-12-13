from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    CheckConstraint,
    Connection,
    DateTime,
    Index,
    String,
    Table,
    Text,
    Uuid,
    event,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.timeutils import utcnow
from app.db.base import Base
from app.models.enums import IncidentStatus, Severity, sql_values

if TYPE_CHECKING:  # names only exist for annotations; SQLAlchemy resolves them late
    from app.models.ai_insight import AIInsight
    from app.models.incident_note import IncidentNote


class Incident(Base):
    __tablename__ = "incidents"
    __table_args__ = (
        CheckConstraint(f"severity IN ({sql_values(Severity)})", name="severity_valid"),
        CheckConstraint(f"status IN ({sql_values(IncidentStatus)})", name="status_valid"),
        CheckConstraint(
            "resolved_at IS NULL OR resolved_at >= started_at",
            name="resolved_after_started",
        ),
        Index("ix_incidents_status_created_at", "status", "created_at"),
        Index("ix_incidents_severity", "severity"),
        Index("ix_incidents_service", "service"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    severity: Mapped[str] = mapped_column(
        String(16), nullable=False, default=Severity.sev3.value
    )
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default=IncidentStatus.open.value
    )
    service: Mapped[str | None] = mapped_column(String(100))
    reporter: Mapped[str] = mapped_column(String(120), nullable=False)
    assignee: Mapped[str | None] = mapped_column(String(120))
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    notes: Mapped[list[IncidentNote]] = relationship(
        back_populates="incident",
        cascade="all, delete-orphan",
        order_by="IncidentNote.created_at",
        passive_deletes=True,
    )
    insights: Mapped[list[AIInsight]] = relationship(
        back_populates="incident",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


#: Trigram indexes behind ``?q=`` search (``title ILIKE '%term%' OR
#: description ILIKE '%term%'``), PostgreSQL only. A leading wildcard cannot
#: use a btree, so without these every search scans the whole table; see
#: docs/performance.md for the measurements. Created by migration
#: 0002_search_trgm_indexes, and here for ``create_all`` on PostgreSQL. SQLite
#: (Render, unit tests) has no pg_trgm and keeps scanning, which is fine at
#: demo size. alembic/env.py leaves these out of drift checks because the
#: models cannot declare an index for one dialect only.
SEARCH_TRGM_INDEXES = {
    "ix_incidents_title_trgm": "title",
    "ix_incidents_description_trgm": "description",
}

@event.listens_for(Incident.__table__, "after_create")
def _create_search_indexes(target: Table, connection: Connection, **_: Any) -> None:
    if connection.dialect.name != "postgresql":
        return
    connection.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
    for name, column in SEARCH_TRGM_INDEXES.items():
        connection.execute(
            text(f"CREATE INDEX IF NOT EXISTS {name} ON {target.name} USING gin ({column} gin_trgm_ops)")
        )
