"""Startup helpers for container deployments (Render and friends).

The Render image runs migrations and, when ``SEED_ON_START`` is true, seeds the
database once. Seeding is idempotent and only happens when the incidents table
is empty, so a restart never duplicates rows.
"""

from __future__ import annotations

import random
from pathlib import Path

from alembic.config import Config
from sqlalchemy import func, select

from alembic import command
from app.core.config import get_settings
from app.db.session import get_session_factory
from app.models.incident import Incident
from app.seed import seed_incidents

ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"


def run_migrations() -> None:
    """Apply every pending Alembic migration."""
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(ALEMBIC_INI.parent / "alembic"))
    cfg.set_main_option("sqlalchemy.url", get_settings().database_url.replace("%", "%%"))
    command.upgrade(cfg, "head")


def seed_if_empty(*, count: int = 50, rng_seed: int = 1337) -> tuple[int, int, int] | None:
    """Seed ``count`` incidents when the table is empty.

    Returns the ``(created, notes, skipped)`` tuple from :func:`seed_incidents`
    when seeding ran, or ``None`` when the database already had incidents.
    """
    session_factory = get_session_factory()
    with session_factory() as session:
        existing = session.scalar(select(func.count()).select_from(Incident)) or 0
        if existing:
            return None
        return seed_incidents(
            session,
            count=count,
            reset=False,
            rng=random.Random(rng_seed),
        )


def prepare_database(
    *,
    seed_on_start: bool,
    count: int = 50,
    rng_seed: int = 1337,
) -> tuple[int, int, int] | None:
    """Migrate, then optionally seed an empty database.

    Migrations always run so a fresh SQLite file (or a Postgres volume) is
    ready before uvicorn starts. Seeding only happens when ``seed_on_start``
    is true and the incidents table is empty.
    """
    run_migrations()
    if not seed_on_start:
        return None
    return seed_if_empty(count=count, rng_seed=rng_seed)


def main() -> None:
    import os

    seed_on_start = os.environ.get("SEED_ON_START", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    result = prepare_database(seed_on_start=seed_on_start)
    if result is not None:
        created, notes, skipped = result
        print(
            f"Startup seed: created {created} incidents and {notes} notes "
            f"(skipped {skipped})."
        )
    else:
        print("Startup seed: skipped (database already has incidents).")


if __name__ == "__main__":
    main()
