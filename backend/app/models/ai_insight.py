from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.timeutils import utcnow
from app.db.base import Base
from app.models.enums import InsightKind, InsightStatus, sql_values

if TYPE_CHECKING:
    from app.models.incident import Incident


class AIInsight(Base):
    """One current insight row per (incident, kind); rows are regenerated in place."""

    __tablename__ = "ai_insights"
    __table_args__ = (
        CheckConstraint(f"kind IN ({sql_values(InsightKind)})", name="kind_valid"),
        CheckConstraint(f"status IN ({sql_values(InsightStatus)})", name="status_valid"),
        UniqueConstraint("incident_id", "kind", name="uq_ai_insights_incident_kind"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    incident_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("incidents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=InsightStatus.pending.value
    )
    content: Mapped[str | None] = mapped_column(Text)
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    model: Mapped[str | None] = mapped_column(String(80))
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    incident: Mapped["Incident"] = relationship(back_populates="insights")
