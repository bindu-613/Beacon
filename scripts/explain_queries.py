#!/usr/bin/env python3
"""Print EXPLAIN (ANALYZE, BUFFERS) for the API's list, search and stats queries.

The statements come from the API's own query builder
(``incident_service.build_list_queries``), compiled for PostgreSQL with the
parameters inlined, so the plans are for exactly the SQL the API sends. Pipe
the output into psql inside the compose database container:

    backend/.venv/Scripts/python.exe scripts/explain_queries.py \\
      | docker compose -p beacon-e2e exec -T db psql -U incident -d incident_tracker

EXPLAIN ANALYZE runs each query for real; they are all reads.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.models.enums import IncidentStatus, Severity  # noqa: E402
from app.models.incident import Incident  # noqa: E402
from app.models.incident_note import IncidentNote  # noqa: E402
from app.services.incident_service import build_list_queries  # noqa: E402
from sqlalchemy import Select, func, select, text  # noqa: E402
from sqlalchemy.dialects import postgresql  # noqa: E402

LIST_SCENARIOS: list[tuple[str, dict[str, Any]]] = [
    ("list: first page, newest first (the default view)", {}),
    ("list: page 21 (offset 500)", {"offset": 500}),
    ("list: status=open", {"status": IncidentStatus.open}),
    ("list: severity=sev1", {"severity": Severity.sev1}),
    ("list: service=core-api", {"service": "core-api"}),
    ("search: q=timeout", {"q": "timeout"}),
]


def sql(statement: Any) -> str:
    compiled = statement.compile(
        dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
    )
    # Inlining renders ESCAPE '\\' with a doubled backslash and doubles every
    # % for the driver's pyformat style; with bound parameters (what the API
    # sends) both are single characters, so undo that for psql.
    return str(compiled).replace("ESCAPE '\\\\'", "ESCAPE '\\'").replace("%%", "%")


def block(title: str, statement: Select[Any] | Any) -> str:
    return f"\\echo '=== {title}'\nEXPLAIN (ANALYZE, BUFFERS, COSTS OFF, SUMMARY ON)\n{sql(statement)};\n"


def statements() -> list[tuple[str, Any]]:
    out: list[tuple[str, Any]] = []
    for title, params in LIST_SCENARIOS:
        count, page = build_list_queries(**params)
        out.append((f"{title}: count", count))
        out.append((f"{title}: page", page))
    out.append(("stats: by status", select(Incident.status, func.count()).group_by(Incident.status)))
    out.append(
        ("stats: by severity", select(Incident.severity, func.count()).group_by(Incident.severity))
    )
    # Any one incident, found by primary key so the lookup itself costs nothing.
    newest = select(Incident.id).order_by(Incident.id).limit(1).scalar_subquery()
    out.append(
        (
            "detail: notes of one incident",
            select(IncidentNote).where(IncidentNote.incident_id == newest).order_by(
                IncidentNote.created_at
            ),
        )
    )
    return out


def main() -> int:
    print("\\pset pager off")
    print(sql(text("SELECT 'incidents', count(*) FROM incidents UNION ALL "
                   "SELECT 'notes', count(*) FROM incident_notes")) + ";")
    for title, statement in statements():
        print(block(title, statement))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
