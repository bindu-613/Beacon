"""Seed the local database with realistic application-support incidents."""

from __future__ import annotations

import argparse
import random
import uuid
from datetime import UTC, datetime, timedelta
from typing import TypedDict

from sqlalchemy import delete, func, insert, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import get_session_factory
from app.models.ai_insight import AIInsight
from app.models.enums import IncidentStatus, NoteType, Severity
from app.models.incident import Incident
from app.models.incident_note import IncidentNote

REPORTERS = [
    "dana.whitfield@support",
    "marcus.lee@support",
    "priya.raman@support",
    "sofia.alvarez@support",
    "tom.becker@support",
    "oncall@platform",
]

AUTHORS = [
    "dana.whitfield@support",
    "marcus.lee@support",
    "priya.raman@support",
    "sofia.alvarez@support",
    "jonas.keller@platform",
    "amara.osei@platform",
    "liam.foster@integrations",
    "svc-monitoring@platform",
]

REGIONS = [
    "us-east-1",
    "eu-west-1",
    "ap-south-1",
    "dedicated tenant acme",
]

# Application-support scenarios: workflow failures, database timeouts and
# integration errors, each with the kind of notes a support engineer writes.
class Scenario(TypedDict):
    title: str
    service: str
    severity: Severity
    description: str
    notes: list[tuple[NoteType, str]]


SCENARIOS: list[Scenario] = [
    {
        "title": "Workflow runs stuck in queued state",
        "service": "workflow-engine",
        "severity": Severity.sev2,
        "description": (
            "Customers report approval and onboarding workflows that never leave the "
            "queued state. Queue depth grows steadily and no worker errors are visible "
            "in the last hour."
        ),
        "notes": [
            (
                NoteType.update,
                "Queue depth is 42k and climbing. Workers are healthy, but the scheduler "
                "is not dispatching new batches.",
            ),
            (
                NoteType.comment,
                "Reproduced on staging after the 4.18 worker rollout; rolling workers back "
                "to 4.17 to confirm.",
            ),
            (
                NoteType.system,
                "Alert 'workflow_queue_depth_high' fired for eu-west-1.",
            ),
        ],
    },
    {
        "title": "SQL timeout on nightly analytics refresh",
        "service": "reporting-api",
        "severity": Severity.sev2,
        "description": (
            "The nightly analytics materialization exceeds the 30s statement timeout for "
            "tenants with more than 500k events, leaving dashboards on yesterday's data."
        ),
        "notes": [
            (
                NoteType.update,
                "Query plan changed after the events table index rebuild; the planner now "
                "does a sequential scan over 90 days of partitions.",
            ),
            (
                NoteType.comment,
                "Raised statement_timeout to 90s for the job while we add a covering index "
                "on (tenant_id, occurred_at).",
            ),
        ],
    },
    {
        "title": "Salesforce contact sync failing with 401 after token refresh",
        "service": "salesforce-sync",
        "severity": Severity.sev1,
        "description": (
            "Contact and account sync jobs fail immediately after the OAuth token refresh, "
            "so changes made in Salesforce never reach the app."
        ),
        "notes": [
            (
                NoteType.update,
                "Refresh token exchange returns 401 invalid_grant; the connected app "
                "certificate was rotated on Tuesday.",
            ),
            (
                NoteType.comment,
                "Uploaded the new certificate and re-authorized the integration for both "
                "sandboxes. Backfill job queued for the affected accounts.",
            ),
        ],
    },
    {
        "title": "Outbound email queue backing up",
        "service": "notification-service",
        "severity": Severity.sev2,
        "description": (
            "Transactional email is delayed 20-40 minutes. The provider reports elevated "
            "latency in its EU region."
        ),
        "notes": [
            (
                NoteType.update,
                "Provider status page shows degraded EU delivery. Failover region is "
                "configured but disabled.",
            ),
            (
                NoteType.comment,
                "Enabled the failover region and drained the backlog within 12 minutes.",
            ),
        ],
    },
    {
        "title": "Postgres connection pool exhausted during month-end batch",
        "service": "core-api",
        "severity": Severity.sev1,
        "description": (
            "All API requests return 500 with 'QueuePool limit of size 20 overflow 10 "
            "reached' while the month-end billing batch runs."
        ),
        "notes": [
            (
                NoteType.update,
                "Billing batch opens one connection per tenant and holds it for the whole "
                "run instead of per chunk.",
            ),
            (
                NoteType.comment,
                "Serialized the batch and capped concurrency at 4; API latency is back "
                "under 300ms p95.",
            ),
            (
                NoteType.system,
                "PagerDuty incident PD-2291 opened for core-api availability.",
            ),
        ],
    },
    {
        "title": "Zendesk webhook retries failing with 502 from integration gateway",
        "service": "integration-gateway",
        "severity": Severity.sev2,
        "description": (
            "Ticket update webhooks are retried for hours and eventually dropped. Gateway "
            "logs show 502 responses from an upstream plugin host."
        ),
        "notes": [
            (
                NoteType.update,
                "The plugin container is OOM-killed roughly every 40 minutes; memory limit "
                "is 256Mi.",
            ),
            (
                NoteType.comment,
                "Raised the memory limit to 1Gi and disabled the unused attachment parser "
                "plugin that leaks buffers.",
            ),
        ],
    },
    {
        "title": "Bulk CSV import rejects files with a UTF-8 BOM",
        "service": "import-service",
        "severity": Severity.sev3,
        "description": (
            "Imports exported from Excel fail validation with 'unknown column name' because "
            "the byte-order mark is parsed as part of the first header."
        ),
        "notes": [
            (
                NoteType.update,
                "Confirmed the header is read as the BOM plus 'email' for affected files.",
            ),
            (
                NoteType.comment,
                "Strip the BOM before header parsing. Workaround for customers is to save "
                "as CSV UTF-8 from Google Sheets.",
            ),
        ],
    },
    {
        "title": "Scheduled workflow triggers fire twice after DST change",
        "service": "scheduler",
        "severity": Severity.sev3,
        "description": (
            "Daily 02:00 workflows ran twice for tenants in Europe after the daylight-saving "
            "switch, creating duplicate invoices."
        ),
        "notes": [
            (
                NoteType.update,
                "Cron expressions are evaluated in local time without DST awareness, so the "
                "02:00 slot occurs twice on the switch date.",
            ),
            (
                NoteType.comment,
                "Schedules are now evaluated in UTC; deduplicating the affected invoices for "
                "14 tenants.",
            ),
        ],
    },
    {
        "title": "Shopify order sync drops line items for multi-currency orders",
        "service": "shopify-sync",
        "severity": Severity.sev2,
        "description": (
            "Orders in a non-default currency are imported with an empty line item list, so "
            "fulfilment sees zero units."
        ),
        "notes": [
            (
                NoteType.update,
                "Presentment-currency payloads nest line items under a different key; the "
                "mapper only reads the shop-currency shape.",
            ),
            (
                NoteType.comment,
                "Mapper fix shipped; backfilled 233 orders and verified totals against the "
                "Shopify admin.",
            ),
        ],
    },
    {
        "title": "Dashboard load times above 8s for large tenants",
        "service": "reporting-api",
        "severity": Severity.sev3,
        "description": (
            "Accounts with more than 5k assets see p95 load times of 8-12s on the overview "
            "dashboard."
        ),
        "notes": [
            (
                NoteType.update,
                "The overview widget recomputes asset health per request instead of reading "
                "the cached rollup table.",
            ),
            (
                NoteType.comment,
                "Switched to the rollup table; p95 down to 1.4s on the largest tenant.",
            ),
        ],
    },
    {
        "title": "SSO login failures for mixed-case email domains",
        "service": "auth-service",
        "severity": Severity.sev2,
        "description": (
            "Users whose identity provider returns a mixed-case address cannot sign in; the "
            "domain allowlist check is case-sensitive."
        ),
        "notes": [
            (
                NoteType.update,
                "Normalising the email domain before the allowlist comparison fixes sign-in "
                "for the reported tenant.",
            ),
            (
                NoteType.comment,
                "Rolled out to 10% of tenants; watching the sign-in error rate for 24h "
                "before the full rollout.",
            ),
        ],
    },
    {
        "title": "Duplicate incidents created from monitoring alerts",
        "service": "alerting-pipeline",
        "severity": Severity.sev3,
        "description": (
            "A single monitoring alert produces 3-6 duplicate incidents because the "
            "deduplication key includes the pod name."
        ),
        "notes": [
            (
                NoteType.update,
                "Dedup key is built from alert name plus pod hash, so every restart creates "
                "a new incident.",
            ),
            (
                NoteType.comment,
                "Keyed deduplication on alert name plus service instead; cleaning up "
                "today's duplicates.",
            ),
        ],
    },
    {
        "title": "Nightly database backup failing on lock timeout",
        "service": "platform-ops",
        "severity": Severity.sev2,
        "description": (
            "The nightly logical backup aborts after 10 minutes with 'canceling statement "
            "due to lock timeout', leaving no restore point for the day."
        ),
        "notes": [
            (
                NoteType.update,
                "Backup takes an ACCESS SHARE lock while the reindex job holds an ACCESS "
                "EXCLUSIVE lock on the same table.",
            ),
            (
                NoteType.comment,
                "Moved the backup window two hours later and set lock_timeout to 5 minutes "
                "with retries.",
            ),
        ],
    },
    {
        "title": "Webhook delivery latency spikes above SLA",
        "service": "integration-gateway",
        "severity": Severity.sev2,
        "description": (
            "Outbound webhook p95 delivery time jumped from 400ms to 6s; customers report "
            "duplicate-triggered automations."
        ),
        "notes": [
            (
                NoteType.update,
                "Retry backoff is applied to healthy endpoints after a single 5xx from a "
                "shared upstream.",
            ),
            (
                NoteType.comment,
                "Scoped circuit breaking per endpoint; latency back to 500ms p95 and retry "
                "volume normal.",
            ),
        ],
    },
    {
        "title": "Attachment previews return 403 after storage credential rotation",
        "service": "file-service",
        "severity": Severity.sev1,
        "description": (
            "Signed URLs for attachment previews are rejected after the storage access key "
            "rotation; uploads still work."
        ),
        "notes": [
            (
                NoteType.update,
                "Preview workers still read the old key from the mounted secret; the secret "
                "was updated but never reloaded.",
            ),
            (
                NoteType.comment,
                "Restarted the preview workers and verified presigned upload and download "
                "paths in both regions.",
            ),
            (
                NoteType.system,
                "Synthetic check 'attachment_preview_us' failing since 03:12 UTC.",
            ),
        ],
    },
]


def _combinations() -> list[tuple[Scenario, str]]:
    """Deterministic (scenario, region) order.

    Repeated runs must pick the same set of incidents, otherwise a second seed
    would add new rows instead of recognising the existing ones. The order still
    covers every scenario before repeating one, so a 50-incident seed spans the
    whole catalogue of support scenarios.
    """
    regions = len(REGIONS)
    scenarios = len(SCENARIOS)
    return [
        (SCENARIOS[index % scenarios], REGIONS[(index // scenarios) % regions])
        for index in range(scenarios * regions)
    ]


def _incident_title(scenario: Scenario, region: str) -> str:
    """Stable natural key used to keep repeated seed runs from duplicating rows."""
    return f"{scenario['title']} ({region})"


def _build_incident(
    rng: random.Random, scenario: Scenario, region: str, now: datetime
) -> Incident:
    started_at = now - timedelta(minutes=rng.randint(45, 60 * 24 * 90))
    created_at = started_at + timedelta(seconds=rng.randint(15, 240))

    incident_status = rng.choices(
        population=list(IncidentStatus),
        weights=[22, 26, 14, 26, 12],
        k=1,
    )[0]

    if rng.random() < 0.65:
        severity = scenario["severity"]
    else:
        severity = rng.choices(list(Severity), weights=[10, 30, 45, 15], k=1)[0]

    resolved_at = None
    if incident_status in (IncidentStatus.resolved, IncidentStatus.closed):
        resolved_at = min(
            now, started_at + timedelta(minutes=rng.randint(30, 60 * 48))
        )

    updated_at = resolved_at or min(
        now, created_at + timedelta(minutes=rng.randint(5, 600))
    )

    return Incident(
        title=_incident_title(scenario, region),
        description=scenario["description"],
        severity=severity.value,
        status=incident_status.value,
        service=scenario["service"],
        reporter=rng.choice(REPORTERS),
        assignee=rng.choice(AUTHORS) if rng.random() < 0.85 else None,
        started_at=started_at,
        resolved_at=resolved_at,
        created_at=created_at,
        updated_at=updated_at,
    )


def _build_notes(
    rng: random.Random, scenario: Scenario, incident: Incident
) -> list[IncidentNote]:
    # Notes must sit inside the incident's own window: never before it started and
    # never after its last update (resolved_at == updated_at once it is closed).
    window_end = incident.updated_at
    window_start = incident.started_at
    span = max((window_end - window_start).total_seconds(), 900.0)

    templates = list(scenario["notes"])
    notes: list[IncidentNote] = []
    for index, (note_type, body) in enumerate(templates):
        offset = span * (index + 1) / (len(templates) + 1)
        created_at = window_start + timedelta(seconds=offset + rng.uniform(-90, 90))
        created_at = min(max(created_at, window_start), window_end)
        notes.append(
            IncidentNote(
                incident_id=incident.id,
                author=rng.choice(AUTHORS),
                body=str(body),
                note_type=note_type.value,
                created_at=created_at,
                updated_at=created_at,
            )
        )
    return notes


def seed_incidents(
    session: Session, *, count: int = 50, reset: bool = False, rng: random.Random
) -> tuple[int, int, int]:
    """Create the demo dataset, skipping incidents that already exist.

    Incidents are keyed on their generated title, so running the seed twice is a
    no-op for the rows it already created instead of duplicating them. Incidents
    that were deleted by hand are recreated on the next run.

    Returns ``(incidents_created, notes_created, incidents_skipped)``.
    """
    if reset:
        # Delete children first so this works even without ON DELETE CASCADE.
        session.execute(delete(AIInsight))
        session.execute(delete(IncidentNote))
        session.execute(delete(Incident))
        session.commit()

    existing_titles = set(session.scalars(select(Incident.title)))

    now = datetime.now(UTC)
    combinations = _combinations()

    seeded_incidents = 0
    seeded_notes = 0
    skipped_incidents = 0
    for index in range(count):
        scenario, region = combinations[index % len(combinations)]
        title = _incident_title(scenario, region)
        if title in existing_titles:
            skipped_incidents += 1
            continue

        incident = _build_incident(rng, scenario, region, now)
        session.add(incident)
        session.flush()  # assigns the UUID used by the notes
        existing_titles.add(title)

        for note in _build_notes(rng, scenario, incident):
            session.add(note)
            seeded_notes += 1
        seeded_incidents += 1

    session.commit()
    return seeded_incidents, seeded_notes, skipped_incidents


#: Size of the --large dataset used for the performance study (docs/performance.md).
LARGE_COUNT = 50_000
_BATCH = 2_000


def _columns(row: object, columns: list[str]) -> dict[str, object]:
    return {name: getattr(row, name) for name in columns}


def seed_large(
    session: Session, *, count: int = LARGE_COUNT, reset: bool = False, rng: random.Random
) -> tuple[int, int]:
    """Bulk-insert ``count`` incidents with the same scenarios, notes and spread.

    The demo seed keys rows on their title, which only has a few hundred
    distinct values; here every title gets a ``#n`` suffix so the set is as
    large as asked. Rows are built with the same helpers as the demo seed (so
    statuses, severities, timelines and notes per incident are distributed the
    same way) and inserted in batches with Core ``insert`` instead of one ORM
    object at a time. Returns ``(incidents, notes)``.
    """
    if reset:
        session.execute(delete(AIInsight))
        session.execute(delete(IncidentNote))
        session.execute(delete(Incident))
        session.commit()

    incident_columns = [c.key for c in Incident.__table__.columns]
    note_columns = [c.key for c in IncidentNote.__table__.columns]
    now = datetime.now(UTC)
    combinations = _combinations()
    incidents_done = notes_done = 0

    for start in range(0, count, _BATCH):
        incident_rows: list[dict[str, object]] = []
        note_rows: list[dict[str, object]] = []
        for index in range(start, min(start + _BATCH, count)):
            scenario, region = combinations[index % len(combinations)]
            incident = _build_incident(rng, scenario, region, now)
            incident.id = uuid.uuid4()
            incident.title = f"{incident.title} #{index + 1}"
            incident_rows.append(_columns(incident, incident_columns))
            for note in _build_notes(rng, scenario, incident):
                note.id = uuid.uuid4()
                note_rows.append(_columns(note, note_columns))
        session.execute(insert(Incident), incident_rows)
        session.execute(insert(IncidentNote), note_rows)
        session.commit()
        incidents_done += len(incident_rows)
        notes_done += len(note_rows)
        print(f"  {incidents_done}/{count} incidents", flush=True)

    return incidents_done, notes_done


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=50, help="number of incidents to create")
    parser.add_argument(
        "--reset", action="store_true", help="delete existing incidents, notes and insights first"
    )
    parser.add_argument("--seed", type=int, default=1337, dest="rng_seed")
    parser.add_argument(
        "--large",
        action="store_true",
        help=f"bulk-insert a performance dataset ({LARGE_COUNT:,} incidents unless --count is given)",
    )
    args = parser.parse_args()

    if args.large:
        count = args.count if args.count != 50 else LARGE_COUNT
        with get_session_factory()() as session:
            incidents, notes = seed_large(
                session, count=count, reset=args.reset, rng=random.Random(args.rng_seed)
            )
        print(f"Seeded {incidents} incidents and {notes} notes into {get_settings().database_url}")
        return

    session_factory = get_session_factory()
    with session_factory() as session:
        incidents, notes, skipped = seed_incidents(
            session,
            count=args.count,
            reset=args.reset,
            rng=random.Random(args.rng_seed),
        )
        breakdown = session.execute(
            select(Incident.status, func.count()).group_by(Incident.status)
        ).all()

    print(f"Seeded {incidents} incidents and {notes} notes into {get_settings().database_url}")
    if skipped:
        print(f"  skipped {skipped} incidents that were already seeded")
    for status_value, total in sorted(breakdown):
        print(f"  {status_value:12s} {total}")


if __name__ == "__main__":
    main()
