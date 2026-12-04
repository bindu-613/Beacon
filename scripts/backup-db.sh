#!/usr/bin/env bash
# Dump the production database to a dated, gzipped SQL file on the instance.
#
#   ./scripts/backup-db.sh
#   BACKUP_DIR=/var/backups/beacon ./scripts/backup-db.sh
#
# Run it from the repository root (cron does this for you, see
# docs/deploy-aws.md). The dump is taken through `docker compose exec`, so
# nothing has to be installed on the host beyond Docker.
set -euo pipefail

cd "$(dirname "$0")/.."

COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.prod.yml}"
BACKUP_DIR="${BACKUP_DIR:-$HOME/beacon-backups}"
KEEP_DAYS="${KEEP_DAYS:-14}"
ENV_FILE="${ENV_FILE:-.env}"

if [[ ! -f "$ENV_FILE" ]]; then
  echo "error: $ENV_FILE not found; run this from the repository root on the server" >&2
  exit 1
fi

# Read one value from the env file without sourcing it: sourcing would expand
# `$` and run anything a password happens to contain.
read_env() {
  local key="$1" fallback="$2" value
  value="$(grep -E "^[[:space:]]*${key}=" "$ENV_FILE" | tail -n 1 | cut -d= -f2- || true)"
  value="${value%\"}"; value="${value#\"}"
  printf '%s' "${value:-$fallback}"
}

db_name="$(read_env POSTGRES_DB incident_tracker)"
db_user="$(read_env POSTGRES_USER incident)"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
target="$BACKUP_DIR/beacon-${stamp}.sql.gz"

mkdir -p "$BACKUP_DIR"

# --clean --if-exists makes the dump replayable over an existing database.
docker compose -f "$COMPOSE_FILE" exec -T db \
  pg_dump --username "$db_user" --dbname "$db_name" --no-owner --clean --if-exists \
  | gzip > "$target.partial"
mv "$target.partial" "$target"

# Keep the disk bounded: the dump lives on the same volume as the database.
find "$BACKUP_DIR" -maxdepth 1 -name 'beacon-*.sql.gz' -mtime "+$KEEP_DAYS" -delete

echo "wrote $target ($(du -h "$target" | cut -f1))"
echo "restore with: gunzip -c $target | docker compose -f $COMPOSE_FILE exec -T db psql --username $db_user --dbname $db_name"
