from __future__ import annotations

from logging.config import fileConfig

from sqlalchemy import engine_from_config, pool

from alembic import context
from app import models  # noqa: F401  (import registers every mapper)
from app.core.config import get_settings
from app.db.base import Base
from app.models.incident import SEARCH_TRGM_INDEXES

config = context.config

if config.config_file_name is not None:
    # Keep the app's loggers: fileConfig disables every existing logger by
    # default, which silenced them for the rest of a process that migrated
    # in-process (app.startup.run_migrations, the migration tests).
    fileConfig(config.config_file_name, disable_existing_loggers=False)

config.set_main_option("sqlalchemy.url", get_settings().database_url.replace("%", "%%"))
target_metadata = Base.metadata


def include_object(
    obj: object, name: str | None, type_: str, reflected: bool, compare_to: object
) -> bool:
    """Skip the PostgreSQL-only search indexes in autogenerate and ``alembic check``.

    They exist in the database (migration 0002) but cannot be declared on the
    models for one dialect only; see app/models/incident.py.
    """
    return not (type_ == "index" and name in SEARCH_TRGM_INDEXES)


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,
        compare_type=True,
        include_object=include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=True,
            compare_type=True,
            include_object=include_object,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
