#!/bin/sh
# Render/production entrypoint: migrate, optionally seed, then exec the server.
set -e

alembic upgrade head

if [ "${SEED_ON_START:-false}" = "true" ]; then
    python -c "from app.startup import seed_if_empty; r = seed_if_empty(); print('Startup seed: ' + ('created %d incidents and %d notes (skipped %d).' % r if r else 'skipped (database already has incidents).'))"
fi

exec "$@"
