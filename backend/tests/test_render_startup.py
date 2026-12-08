"""Render startup path: migrate, then seed only when the database is empty."""

from __future__ import annotations

from sqlalchemy import func, select

from app.core.config import get_settings
from app.db.session import get_session_factory, reset_db_state
from app.models.incident import Incident
from app.startup import prepare_database


def _setup(monkeypatch, tmp_path):
    db_path = tmp_path / "render.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path}")
    monkeypatch.setenv("ENVIRONMENT", "production")
    get_settings.cache_clear()
    reset_db_state()
    return db_path


def test_startup_seeds_fifty_incidents_into_an_empty_database(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)

    result = prepare_database(seed_on_start=True)

    assert result is not None
    created, notes, skipped = result
    assert created == 50
    assert notes > 0
    assert skipped == 0

    with get_session_factory()() as session:
        assert session.scalar(select(func.count()).select_from(Incident)) == 50


def test_startup_is_idempotent_on_restart(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)

    first = prepare_database(seed_on_start=True)
    assert first is not None and first[0] == 50

    second = prepare_database(seed_on_start=True)
    assert second is None

    with get_session_factory()() as session:
        assert session.scalar(select(func.count()).select_from(Incident)) == 50


def test_seed_is_skipped_when_the_database_is_not_empty(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)

    # Migrate first without seeding, then leave one row behind.
    prepare_database(seed_on_start=False)
    with get_session_factory()() as session:
        session.add(Incident(title="already here", reporter="tester"))
        session.commit()

    result = prepare_database(seed_on_start=True)

    assert result is None
    with get_session_factory()() as session:
        assert session.scalar(select(func.count()).select_from(Incident)) == 1


def test_seed_on_start_false_leaves_an_empty_database(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)

    result = prepare_database(seed_on_start=False)

    assert result is None
    with get_session_factory()() as session:
        assert session.scalar(select(func.count()).select_from(Incident)) == 0
