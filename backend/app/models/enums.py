from __future__ import annotations

from enum import Enum


class Severity(str, Enum):
    sev1 = "sev1"
    sev2 = "sev2"
    sev3 = "sev3"
    sev4 = "sev4"


class IncidentStatus(str, Enum):
    open = "open"
    in_progress = "in_progress"
    mitigated = "mitigated"
    resolved = "resolved"
    closed = "closed"


class NoteType(str, Enum):
    update = "update"
    comment = "comment"
    system = "system"


class InsightKind(str, Enum):
    summary = "summary"
    root_cause = "root_cause"


class InsightStatus(str, Enum):
    pending = "pending"
    ready = "ready"
    failed = "failed"


def sql_values(enum_cls: type[Enum]) -> str:
    """Render enum members as a SQL ``IN`` list (used by CHECK constraints)."""
    return ", ".join(f"'{member.value}'" for member in enum_cls)
