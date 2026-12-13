"""trigram indexes for incident search (PostgreSQL only)

Revision ID: 0002_search_trgm_indexes
Revises: 0001_initial
Create Date: 2026-12-13 00:00:00.000000

``GET /incidents?q=`` filters on ``title ILIKE '%term%' OR description ILIKE
'%term%'``. With a leading wildcard no btree helps, so on 50,000 incidents
each search query scanned the whole table (150-240 ms in EXPLAIN ANALYZE).
pg_trgm GIN indexes serve ILIKE with any wildcard placement; the measurements
are in docs/performance.md.

On SQLite (the Render demo and the unit tests) this migration does nothing.
pg_trgm is a trusted extension since PostgreSQL 13, so the database owner can
create it without superuser rights.
"""

from __future__ import annotations

from alembic import op

revision = "0002_search_trgm_indexes"
down_revision = "0001_initial"
branch_labels = None
depends_on = None

INDEXES = {
    "ix_incidents_title_trgm": "title",
    "ix_incidents_description_trgm": "description",
}


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    for name, column in INDEXES.items():
        op.execute(f"CREATE INDEX IF NOT EXISTS {name} ON incidents USING gin ({column} gin_trgm_ops)")


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    for name in INDEXES:
        op.execute(f"DROP INDEX IF EXISTS {name}")
    # The extension stays: other objects may depend on it.
