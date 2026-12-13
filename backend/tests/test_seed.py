"""Seed data must be internally consistent and safe to re-run."""

from __future__ import annotations

import random

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.incident import Incident
from app.models.incident_note import IncidentNote
from app.seed import seed_incidents


def _count(session: Session, model: type) -> int:
    session.expire_all()
    return session.scalar(select(func.count()).select_from(model)) or 0


def test_seeded_notes_fall_inside_the_incident_window(db_session: Session) -> None:
    incident_count, note_count, skipped = seed_incidents(
        db_session, count=20, reset=False, rng=random.Random(7)
    )

    assert incident_count == 20
    assert note_count > 0
    assert skipped == 0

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


def test_running_the_seed_twice_does_not_duplicate_rows(db_session: Session) -> None:
    first = seed_incidents(db_session, count=12, reset=False, rng=random.Random(3))
    incidents_after_first = _count(db_session, Incident)
    notes_after_first = _count(db_session, IncidentNote)

    second = seed_incidents(db_session, count=12, reset=False, rng=random.Random(99))

    assert first[0] == 12
    assert second == (0, 0, 12)
    assert _count(db_session, Incident) == incidents_after_first == 12
    assert _count(db_session, IncidentNote) == notes_after_first


def test_reset_replaces_the_dataset_instead_of_appending(db_session: Session) -> None:
    seed_incidents(db_session, count=15, reset=False, rng=random.Random(5))

    created, _notes, skipped = seed_incidents(
        db_session, count=5, reset=True, rng=random.Random(5)
    )

    assert (created, skipped) == (5, 0)
    assert _count(db_session, Incident) == 5


def test_reseed_restores_incidents_deleted_by_hand(db_session: Session) -> None:
    seed_incidents(db_session, count=6, reset=False, rng=random.Random(11))

    victim = db_session.scalars(select(Incident)).first()
    assert victim is not None
    removed_title = victim.title
    db_session.delete(victim)
    db_session.commit()

    created, _notes, skipped = seed_incidents(
        db_session, count=6, reset=False, rng=random.Random(11)
    )

    assert (created, skipped) == (1, 5)
    assert _count(db_session, Incident) == 6
    assert removed_title in set(db_session.scalars(select(Incident.title)))


def test_large_seed_creates_unique_rows_in_batches(db_session: Session) -> None:
    from app.seed import seed_large

    # More rows than the scenario catalogue and more than one batch.
    incidents, notes = seed_large(db_session, count=2_500, rng=random.Random(3))

    assert incidents == 2_500
    assert _count(db_session, Incident) == 2_500
    assert _count(db_session, IncidentNote) == notes
    titles = db_session.scalar(select(func.count(func.distinct(Incident.title))))
    assert titles == 2_500


def test_large_seed_keeps_the_demo_proportions(db_session: Session) -> None:
    from app.seed import _combinations, seed_large

    # One full cycle of scenarios: the demo seed's maximum distinct set.
    cycle = len(_combinations())
    demo, demo_notes, _ = seed_incidents(db_session, count=cycle, reset=True, rng=random.Random(5))
    large, large_notes = seed_large(db_session, count=cycle, reset=True, rng=random.Random(5))
    # Same scenarios and note templates, so the same notes per incident.
    assert demo == large == cycle
    assert large_notes == demo_notes


def test_large_seed_notes_stay_inside_their_incident(db_session: Session) -> None:
    from app.seed import seed_large

    seed_large(db_session, count=300, rng=random.Random(9))
    db_session.expire_all()
    incidents = {i.id: i for i in db_session.scalars(select(Incident))}
    for note in db_session.scalars(select(IncidentNote)):
        incident = incidents[note.incident_id]
        assert incident.started_at <= note.created_at <= incident.updated_at
