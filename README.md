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

## Testing

```bash
cd backend && .venv/Scripts/python.exe -m pytest
cd backend && .venv/Scripts/python.exe -m ruff check .
cd frontend && bun run typecheck && bun run build
```
