"""Seed data must be internally consistent."""

from __future__ import annotations

import random

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.incident import Incident
from app.models.incident_note import IncidentNote
from app.seed import seed_incidents


def test_seeded_notes_fall_inside_the_incident_window(db_session: Session) -> None:
    incident_count, note_count = seed_incidents(
        db_session, count=20, reset=False, rng=random.Random(7)
    )

    assert incident_count == 20
    assert note_count > 0

    db_session.expire_all()
    incidents = {incident.id: incident for incident in db_session.scalars(select(Incident))}
    notes = list(db_session.scalars(select(IncidentNote)))

    assert len(notes) == note_count
    for note in notes:
        parent = incidents[note.incident_id]
        assert parent.started_at <= note.created_at <= parent.updated_at, (
            f"note {note.id} at {note.created_at} outside "
            f"[{parent.started_at}, {parent.updated_at}]"
        )
