# Beacon — incident tracker

An incident tracker with an AI insights layer. A React/Vite frontend talks to a
FastAPI + SQLAlchemy API that stores incidents, their timeline notes, and one
current AI insight per kind (`summary`, `root_cause`).

## How to run locally

Backend (SQLite by default):

```bash
cd backend
python -m venv .venv
.venv/Scripts/python.exe -m pip install -e ".[dev]"   # Windows
# source .venv/bin/activate && pip install -e ".[dev]"  # macOS / Linux
cp .env.example .env                                  # then fill in what you need
.venv/Scripts/python.exe -m alembic upgrade head
.venv/Scripts/python.exe -m app.seed --reset
.venv/Scripts/python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Frontend:

```bash
cd frontend
bun install
bun run dev      # http://127.0.0.1:5173, proxies /api and /health to :8000
```

## Reset and reseed the demo data

The database holds demo incidents, so the quickest way back to a known-good
state is a reset plus a reseed:

```bash
cd backend
.venv/Scripts/python.exe -m app.seed --reset    # wipe incidents, notes, insights, then recreate them
```

`python -m app.seed` on its own is idempotent: incidents are keyed on their
generated title, so a second run creates nothing and reports how many it
skipped. Incidents you deleted by hand are recreated on the next run, while
incidents you created yourself are left untouched. Use `--reset` when you want
a clean dataset (this also deletes generated insights), and `--count N` /
`--seed N` to change the size or the random layout.

To start over from an empty database instead, delete the local SQLite file and
re-apply the migrations:

```bash
cd backend
rm incident_tracker.db
.venv/Scripts/python.exe -m alembic upgrade head
.venv/Scripts/python.exe -m app.seed
```

## How to run with Docker

The stack is Postgres 16 + the FastAPI image + nginx serving the built frontend:

```bash
docker compose up --build
```

- **web** — nginx serving the Vite build and proxying `/api` and `/health` to the API: <http://localhost:8080>
- **api** — FastAPI on <http://localhost:8010>, runs `alembic upgrade head` before starting
- **db** — Postgres 16, data kept in the `db-data` volume

Configuration comes from the environment: copy `.env.example` to `.env` to change the
ports, database credentials or the LLM provider (`LLM_PROVIDER=mock` keeps everything
offline and labels the panels as demo mode). No secrets are committed.

```bash
cp .env.example .env          # optional, the defaults above apply otherwise
docker compose up --build -d  # start
docker compose exec api python -m app.seed --reset   # load the demo incidents
docker compose logs -f api    # JSON logs
```

Compose orders the start-up with healthchecks (`db` → `api` → `web`), so the API never
starts against a database that is still booting. To stop, `docker compose down`; add `-v`
to drop the database volume as well.

## Testing

```bash
cd backend && .venv/Scripts/python.exe -m pytest
cd backend && .venv/Scripts/python.exe -m ruff check .
cd frontend && bun run typecheck && bun run build
```
