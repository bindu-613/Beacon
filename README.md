# Beacon

An incident tracker built around the support-engineering workflow: the incident record, a timeline of what responders did, and an AI layer that summarises the record and proposes a root cause.

[![CI](https://github.com/bindu-613/Beacon/actions/workflows/ci.yml/badge.svg)](https://github.com/bindu-613/Beacon/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688)
![React 18](https://img.shields.io/badge/React-18-61DAFB)
![TypeScript 5.6](https://img.shields.io/badge/TypeScript-5.6-3178C6)
![Docker Compose](https://img.shields.io/badge/Docker-Compose-2496ED)

## Live demo

<https://beacon-web-dvat.onrender.com>

It runs on Render's free tier, so the first load can take up to a minute while the service wakes, and the demo data resets whenever the service restarts.

![Beacon walkthrough: incident list, filtering and search, an incident with its timeline, AI summary and root-cause analysis, a new note, and reporting a new incident](docs/demo.gif)

## What it is and why

Beacon is the responder's view of an incident: what broke, how bad it is, who is on it, what has happened since, and what the timeline suggests. The insights layer sits beside the timeline rather than replacing it. Every generated insight is grounded in the incident description and notes, stored as a row you can inspect or delete, and labelled when it came from the offline mock instead of a model.

## Features

- **Incident CRUD** over `sev1`–`sev4` and `open` → `in_progress` → `mitigated` → `resolved` → `closed`, with server-side validation (`resolved_at >= started_at`, trimmed strings, bounded lengths).
- **List, filter, search, paginate**: status, severity, service, assignee, free-text `q` over title and description, created-date range, sorting, and offset paging. Aggregate counts come from `/incidents/stats` for the four stat cards.
- **Timeline notes**: append-only `update`, `comment` and `system` entries, paginated, editable and deletable, cascade-deleted with the incident. A note write bumps the incident's `updated_at`, so "last activity" stays true.
- **AI insights** of two kinds, `summary` and `root_cause`, one current row each. Regenerating replaces the row; the API answers 201 on create and 200 on replace.
- **Validated model output**: replies are parsed as JSON and checked against a Pydantic schema before anything is stored. Bad output becomes a stored `failed` insight and a 502, not malformed JSON on the page.
- **Retries on the retryable**: each call is bounded by `LLM_TIMEOUT_SECONDS` and retried at most `LLM_MAX_RETRIES` times, only for timeouts, 5xx and 408/409/425/429.
- **Prompt grounding**: the prompt carries the incident fields plus a bounded, truncated window of notes, and the system rules forbid inventing causes, owners or outcomes or claiming mitigation without evidence.
- **Demo mode**: the mock provider quotes real details from the record and every panel says so (see below).
- **Structured logging with request IDs**: one JSON line per request, the ID echoed in `X-Request-ID` and in error bodies.
- **Rate limiting** per client IP: 60 writes a minute, 10 insight generations a minute, `429` with `Retry-After` and a logged event. Reads and `/health` are never budgeted.
- **Prometheus metrics** (opt-in, `METRICS_ENABLED`): request counts and latency by route template and status, LLM calls, latency, attempts and tokens (marked `estimated` for the mock), rate-limit rejections, and database query time by SQL verb.
- **Docker** Compose stack (Postgres 16 + API + nginx) and **GitHub Actions** CI covering lint, tests, migrations and image builds.

## Demo mode

The public deployment runs `LLM_PROVIDER=mock`: no API key exists anywhere in it and no model is called. `app/ai/mock.py` reads the same rendered prompt a model would receive, extracts the incident's real details (components, error codes, limits, quoted notes) and assembles a deterministic reply stamped `mock-local`, with confidence 0.0 on root causes. `/health` reports `ai_mode: demo`, which is what makes the UI show the **Demo mode: sample AI output** badge and the footer `sample output · mock-local (no model was called)`.

The real-provider path exists: `anthropic` and `openai` over httpx, `bedrock` through an optional `boto3` extra, and provider selection is covered by the backend tests. It is switched on locally with `LLM_PROVIDER` plus your own key in `backend/.env`, and the deployed stack reads neither.

## Architecture

```mermaid
flowchart LR
    B["Browser<br/>React SPA"] -->|HTTPS| W["web service<br/>nginx: static build + /api proxy"]
    W -->|"/api/v1, /health"| A["API<br/>FastAPI + uvicorn"]
    A -->|SQLAlchemy| D[("database<br/>Postgres 16 in Compose<br/>SQLite on Render")]
    A -->|"LLMProvider protocol"| P{"provider"}
    P -->|"LLM_PROVIDER=mock"| M["mock<br/>offline, deterministic"]
    P -->|"anthropic / openai / bedrock"| R["real model<br/>httpx or boto3"]
```

Request flow: the browser calls `/api/v1/...` on its own origin; nginx serves the built SPA and proxies `/api/` and `/health` to the API. The API router validates the request, the service layer owns the transaction and invariants, and SQLAlchemy writes the row. Generating an insight additionally builds a prompt from the incident and its notes, calls the provider through the `LLMProvider` protocol, validates the JSON with Pydantic and upserts one row per kind.

| Layer | Where | Responsibility |
|---|---|---|
| API | `backend/app/api/v1/` | HTTP shape, status codes, pagination |
| Services | `backend/app/services/` | Transactions, invariants (one insight per kind) |
| Models | `backend/app/models/` | SQLAlchemy tables, enums, constraints |
| Providers | `backend/app/ai/` | Prompt building, client, timeout/retry, mock |
| UI | `frontend/src/pages`, `components` | List, detail with timeline, insight panels |

## Tech stack

| Area | Choice | Why |
|---|---|---|
| Backend | Python 3.12, FastAPI | Typed request/response models, cheap to test with `TestClient` |
| ORM | SQLAlchemy 2 + Alembic | Explicit transactions, migrations checked into the repo |
| Validation | Pydantic v2 / pydantic-settings | The same models validate the API and the model replies |
| Database | SQLite locally and on Render, Postgres 16 in Docker | Zero setup for a demo, a real database when containerised |
| Frontend | React 18, TypeScript, Vite | Fast dev loop, typed API client |
| Data fetching | TanStack Query | Cache invalidation after mutations instead of hand-rolled state |
| Styling | One plain CSS file | No build-time design system to explain |
| Tests | pytest + `TestClient`, vitest + Testing Library | Backend behaviour and demo-badge rendering |
| Tooling | ruff, tsc, Docker Compose, GitHub Actions | Lint, types, reproducible stack, CI on every push |

## Getting started

### With Docker Compose

```bash
docker compose up --build -d
docker compose exec api python -m app.seed --reset   # 50 incidents with notes
```

- Web app: <http://localhost:8080>
- API: <http://localhost:8010> — interactive docs at <http://localhost:8010/docs>
- Postgres 16 in the `db-data` volume, no published port

```bash
docker compose logs -f api    # JSON request logs
docker compose down           # stop, keeping the database volume
docker compose down -v        # stop and drop the volume
```

Compose orders startup by healthcheck (`db` → `api` → `web`), so the API never starts against a database that is still booting. Configuration comes from `.env` (copy `.env.example`); the default ports are 8080 for web and 8010 for the API.

### Without Docker

Backend, SQLite by default:

```bash
cd backend
python -m venv .venv
.venv/Scripts/python.exe -m pip install -e ".[dev]"   # Windows
# source .venv/bin/activate && pip install -e ".[dev]"  # macOS / Linux
.venv/Scripts/python.exe -m alembic upgrade head
.venv/Scripts/python.exe -m app.seed --reset
.venv/Scripts/python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Frontend on <http://127.0.0.1:5173>, proxying `/api` and `/health` to port 8000:

```bash
cd frontend
bun install
bun run dev
```

### Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `ENVIRONMENT` | `local` | `production` refuses a weak Postgres password at startup |
| `DATABASE_URL` | `sqlite:///./incident_tracker.db` | Compose passes a `postgresql+psycopg://` URL; Render uses `sqlite:////tmp/beacon.db` |
| `CORS_ORIGINS` | local Vite origins | JSON array of allowed browser origins |
| `LOG_LEVEL` | `INFO` | Root log level for the JSON logs |
| `METRICS_ENABLED` | `false` | Prometheus metrics at `/metrics` (API port only; nginx does not proxy it). Off on Render |
| `LLM_PROVIDER` | `mock` | `mock`, `anthropic`, `openai` or `bedrock` |
| `LLM_TIMEOUT_SECONDS` | `20` | Per-call bound |
| `LLM_MAX_RETRIES` | `1` | Retries, only for retryable failures |
| `LLM_MAX_NOTES` / `LLM_MAX_NOTE_CHARS` / `LLM_MAX_CONTEXT_CHARS` | `20` / `1200` / `8000` | Prompt budget for the notes window |
| `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` / `AWS_REGION` | unset | Local real-provider use only |
| `RATE_LIMIT_WINDOW_SECONDS` | `60` | Sliding window per client IP |
| `RATE_LIMIT_WRITE_REQUESTS` | `60` | Writes other than insight generation |
| `RATE_LIMIT_INSIGHT_REQUESTS` | `10` | Insight generations |
| `TRUSTED_PROXY` | `false` | Honour `X-Forwarded-For` only behind a proxy that sets it |
| `TRUSTED_PROXY_HOPS` | `0` | With `TRUSTED_PROXY`, how many entries to step left from the end of `X-Forwarded-For`: `0` is the last entry (the address the nearest proxy saw), each extra trusted proxy adds one. Entries further left are never used, and a missing, short or invalid header falls back to the socket address |
| `RATE_LIMIT_DEBUG` | `false` | Diagnostic: one `rate_limit_debug` log line per write showing how its budget key was chosen, with every address masked (`203.0.x.x#hash`). Turn on briefly to check a proxy chain |
| `E2E_MODE` | `false` | Test stack only: mounts `POST /api/v1/__e2e__/reset`. Refused when `ENVIRONMENT=production`; never set in `render.yaml` or `docker-compose.prod.yml` |

### Seeding and resetting data

`python -m app.seed` is idempotent: incidents are keyed on deterministic titles, so a second run creates nothing and reports what it skipped. Deleted seed incidents come back; incidents you created are left alone.

```bash
cd backend
.venv/Scripts/python.exe -m app.seed --reset          # wipe incidents, notes, insights, recreate them
.venv/Scripts/python.exe -m app.seed --count 10       # smaller set
.venv/Scripts/python.exe -m app.seed --seed 7         # different layout
.venv/Scripts/python.exe -m app.seed --large --reset  # 50,000 incidents for performance work (bulk insert)
```

## Testing

```bash
cd backend
.venv/Scripts/python.exe -m pytest        # 140 tests (add --cov for coverage)
.venv/Scripts/python.exe -m ruff check .
.venv/Scripts/python.exe -m mypy          # type-check app/ (config in pyproject.toml)

cd ../frontend
bun run test                              # 8 tests (bun run coverage for coverage)
bun run typecheck && bun run build
```

Those are the offline suites: 140 backend and 8 frontend tests. Two more suites run against the Docker stack: HTTP contract tests in `backend/tests_api/` (`pytest -m api`) and a Playwright suite in `e2e/`. [docs/test-plan.md](docs/test-plan.md) covers how to start the stack for them, what each layer tests, test data and flaky-test handling. The backend suite is offline by construction — an autouse guard in `tests/conftest.py` blocks every httpx transport and every non-loopback socket connect, and `tests/test_network_guard.py` asserts the guard is really in place, so a test that reached a real provider would fail instead of passing by accident. Everything runs against in-memory SQLite created per test.

CI (`.github/workflows/ci.yml`) runs ruff and pytest with `LLM_PROVIDER=mock`, then the frontend typecheck, tests and production build. A migrations job upgrades a fresh Postgres service container and runs `alembic check`, so a model change without a migration fails the build; a final job validates `docker-compose.yml` and builds both images.

## API

All application routes live under `/api/v1`. FastAPI serves the interactive schema at `/docs` and `/openapi.json`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | Liveness plus a database probe and the AI mode |
| GET | `/api/v1/incidents/stats` | Aggregate counts for the stat cards |
| GET | `/api/v1/incidents` | List and filter (`status`, `severity`, `service`, `assignee`, `q`, `created_from`, `created_to`, `sort`, `order`, `limit`, `offset`) |
| POST | `/api/v1/incidents` | Create an incident |
| GET | `/api/v1/incidents/{incident_id}` | One incident; `?include=notes` embeds the timeline |
| PATCH | `/api/v1/incidents/{incident_id}` | Update fields, severity or status |
| DELETE | `/api/v1/incidents/{incident_id}` | Delete the incident and its notes |
| GET | `/api/v1/incidents/{incident_id}/notes` | Paginated timeline notes |
| POST | `/api/v1/incidents/{incident_id}/notes` | Add a note |
| PATCH | `/api/v1/incidents/{incident_id}/notes/{note_id}` | Edit a note |
| DELETE | `/api/v1/incidents/{incident_id}/notes/{note_id}` | Delete a note |
| GET | `/api/v1/incidents/{incident_id}/insights` | Current insights for the incident |
| POST | `/api/v1/incidents/{incident_id}/insights` | Generate or regenerate one kind (`{"kind": "summary"}`) |
| GET | `/api/v1/incidents/{incident_id}/insights/{insight_id}` | One insight |
| DELETE | `/api/v1/incidents/{incident_id}/insights/{insight_id}` | Delete an insight |

## Design decisions

- **One current insight per kind.** A unique constraint on `(incident_id, kind)` plus an upsert means "the summary" is one row that gets replaced, not a growing history. A `pending` row older than `LLM_TIMEOUT_SECONDS × (LLM_MAX_RETRIES + 1) + 30s` is treated as abandoned and taken over, and a lost insert race is reconciled by reloading the row the winner committed.
- **Insights are rows, not a response.** Storing them keeps the panel reproducible, inspectable and deletable, and shows exactly what the model saw at that moment.
- **Validate model output like any other input.** Pydantic schemas run before anything is written, so invalid output is a 502 with a request ID, never malformed JSON in the database.
- **Ground the prompt, do not coax it.** Bounded notes with an explicit truncation marker and rules against inventing causes or claiming mitigation are why the mock reads the same prompt and produces quotes from the record.
- **Timeout plus one retry.** A request cannot hang indefinitely on a provider, and each call logs provider, model, attempts, latency and token counts — never prompts or keys.
- **Request IDs everywhere.** Middleware assigns or propagates `X-Request-ID`, logs one JSON line per request, and puts the ID in error bodies, which is enough to follow one failure without a logging stack.
- **A mock that exercises the real plumbing.** Same prompt, same validation, same storage as a real provider, so the demo and the test suite exercise transport and storage without network access.
- **Free-tier trade-offs.** Two free services and an ephemeral SQLite file cost nothing to run and reset on restart; the alternative was a paid managed database for a demo.

## Deployment

The public demo runs on Render as two free Docker web services: `beacon-api` (FastAPI, SQLite at `/tmp/beacon.db`) and `beacon-web` (nginx serving the SPA and proxying to the API). Startup always runs `alembic upgrade head`, then seeds 50 incidents only when the `incidents` table is empty, so a restart or redeploy resets to a known dataset. No LLM key is configured.

[`docs/deploy-render.md`](docs/deploy-render.md) is the step-by-step guide, including the deploy order, CORS setup, cold starts, free-hour limits and teardown. `render.yaml` is the blueprint. The single-instance AWS Compose stack is still in the repo: [`docs/deploy-aws.md`](docs/deploy-aws.md).

## Limitations and future work

- **No authentication or tenancy.** Every visitor can read and write every incident, and `author` is free text. That is deliberate for a public demo.
- **Rate limits are per process and in memory.** Each worker keeps its own counters and they reset on restart; a real deployment needs Redis or a limiter at the gateway.
- **Generation is synchronous.** A request holds its connection until the provider answers, and a worker that dies mid-call leaves a `pending` row until the stale threshold lets the next request take it over.
- **Demo data is ephemeral on Render.** `/tmp/beacon.db` is recreated on restart, which is why the seed runs on start.
- **SQLite is still the local default.** CI checks migrations on Postgres, but local runs exercise fewer constraints.

Next steps that would make it production-shaped: accounts and per-incident ownership, a shared rate-limit store, queued or streamed insight generation, full-text search, and a scored evaluation set for prompts and models.

## Project structure

```
backend/
  app/api/v1/       routers: incidents, notes, insights
  app/services/     transactions and invariants
  app/models/       SQLAlchemy tables and enums
  app/ai/           prompt builder, provider clients, mock
  alembic/          migrations
  tests/            116 offline tests
frontend/
  src/pages/        incident list, detail, new incident
  src/components/   insights panel, notes panel, badges
  src/api/          typed client and TanStack Query hooks
scripts/            demo recorder, database backup
docs/               Render and AWS guides, demo script, GIF instructions
docker-compose.yml  Postgres + API + nginx for local runs
render.yaml         the two free Docker services
```

## Author

Bindu Madhavi Pandi — [GitHub](https://github.com/bindu-613) · [LinkedIn](https://www.linkedin.com/in/bindu-madhavi-pandi-0552b324a)

No license has been added to this repository yet.
