from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Index, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.timeutils import utcnow
from app.db.base import Base
from app.models.enums import IncidentStatus, Severity, sql_values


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

    notes: Mapped[list["IncidentNote"]] = relationship(
        back_populates="incident",
        cascade="all, delete-orphan",
        order_by="IncidentNote.created_at",
        passive_deletes=True,
    )
    insights: Mapped[list["AIInsight"]] = relationship(
        back_populates="incident",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
