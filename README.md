# Beacon — incident tracker

An incident tracker with an AI insights layer. A React/Vite frontend talks to a
FastAPI + SQLAlchemy API that stores incidents, their timeline notes, and one
current AI insight per kind (`summary`, `root_cause`).

The demo runs fully offline: `LLM_PROVIDER` defaults to a local mock that reads
the same prompt a real model would receive, and every AI panel is labelled
**Demo mode: sample AI output**. The public demo never needs, reads or stores an
LLM API key. To use a real model locally, set `LLM_PROVIDER` and the key in your
own `.env`. The public demo runs in demo mode.

## Live demo

**TODO: add the public URL here.** Replace this paragraph with the Elastic IP or
domain once you have worked through [`docs/deploy-aws.md`](docs/deploy-aws.md) —
for example `http://203.0.113.10`. Nothing is spent when a visitor clicks
around: the deployment runs the mock provider and holds no API key.

A two-minute interview walkthrough lives in
[`docs/demo-script.md`](docs/demo-script.md).

## Live demo (free tier on Render)

**TODO: add the free-tier public URL here** once you have worked through
[`docs/deploy-render.md`](docs/deploy-render.md) — for example
`https://beacon-web-xxxx.onrender.com`. The first load can take about a minute
because the service runs on Render's free tier and may be waking from sleep.

## Architecture (free-tier deployment)

```mermaid
flowchart LR
    B["Browser<br/>React SPA"] -->|HTTPS| W["web service<br/>nginx, non-root uid 101<br/>static build + /api proxy"]
    W -->|"/api/v1, /health over HTTPS"| A["api service<br/>FastAPI + uvicorn<br/>alembic upgrade head on start"]
    A -->|SQLAlchemy| D[("SQLite<br/>/tmp/beacon.db<br/>seeded on start if empty")]
    A -->|LLM_PROVIDER=mock<br/>no key, no network| M["mock provider<br/>in process"]
```

## Overview

Beacon is the responder's view of an incident: what is broken, how bad it is,
who is on it, what has happened since, and what the timeline suggests. The
insights layer sits beside the timeline rather than replacing it — every
generated insight is grounded in the incident description and notes, stored as
a row you can inspect or delete, and never presented as a live model answer
when it came from the mock.

## Features

**Incidents**
- Create, read, update and delete incidents (`sev1`–`sev4`, `open` → `closed`).
- List with filters (status, severity, service, assignee, free-text `q`, created
  date range), sorting and pagination.
- Aggregate counts from `/incidents/stats` drive the list-page summary.
- Server-side validation: severity/status enums, `resolved_at >= started_at`,
  trimmed strings, bounded note length.

**Timeline notes**
- Append-only timeline per incident (`update`, `comment`, `system`), paginated,
  editable and deletable, and cascade-deleted with the incident.
- Note mutations bump the incident's `updated_at`, so "last activity" stays true.

**AI insights**
- Two kinds per incident — `summary` and `root_cause` (with next steps inside
  it) — one current row each; regenerating replaces the row instead of piling up
  versions.
- Output is validated before it is stored (Pydantic), so a bad model response
  surfaces as a clean 502 rather than broken JSON in the database.
- The offline mock quotes real details from the description and notes (error
  codes, components, memory limits) and never claims something was mitigated or
  resolved unless the status or a note says so.

**Operational niceties**
- `/health` reports API, database and AI mode (`demo` vs `live`), used by the
  container healthchecks and by the frontend to decide whether to show the badge.
- Per-client-IP write limits keep the public demo responsive for everyone: 60
  writes a minute, and 10 insight generations a minute, returning `429` with
  `Retry-After` and a logged `rate_limited` event. Reads and `/health` are never
  budgeted, and a limit of `0` turns a bucket off.
- JSON logs, one line per request with a request ID that is echoed back in the
  `X-Request-ID` header and included in error bodies.

## Architecture

The public demo runs on a single EC2 instance; the deploy guide and the cost
breakdown are in [`docs/deploy-aws.md`](docs/deploy-aws.md). The browser only
ever talks to the `web` container — the API and the database stay on the private
Docker network.

```mermaid
flowchart LR
    B["Browser<br/>React SPA"] -->|"HTTP :80<br/>(or HTTPS :443)"| W["web container<br/>nginx, non-root uid 101<br/>static build + /api proxy"]
    W -->|"/api/v1, /health"| A["api container<br/>FastAPI + uvicorn<br/>alembic upgrade head on start"]
    A -->|"SQLAlchemy 2 / psycopg 3"| D[("db container<br/>PostgreSQL 16<br/>named volume db-data")]
    A -->|"LLM_PROVIDER=mock<br/>no key, no network"| M["mock provider<br/>in process"]
    A -.->|"awslogs driver"| CA[("/beacon/api<br/>CloudWatch Logs<br/>7 days")]
    W -.->|"awslogs driver"| CW[("/beacon/web<br/>CloudWatch Logs<br/>7 days")]
```

| Layer | Where | Responsibility |
|---|---|---|
| API | `backend/app/api/v1/` | HTTP shape, status codes, pagination |
| Services | `backend/app/services/` | Transactions, invariants (e.g. one insight per kind) |
| Models | `backend/app/models/` | SQLAlchemy tables, enums, constraints |
| Providers | `backend/app/ai/` | Prompt building, LLM client, timeout/retry, mock |
| UI | `frontend/src/pages`, `components` | List, detail + timeline, insight panels |

Request path in short: browser → `/api/v1/...` (proxied by Vite in dev, nginx in
Docker) → router → service → database; insight generation additionally builds a
prompt from the incident and its notes, calls the provider, validates the reply
and upserts one row.

## How the AI feature works

The demo never calls a real model. `LLM_PROVIDER` defaults to `mock`, the
deployed stack passes no key, and every AI panel carries the "Demo mode: sample
AI output" badge (driven by `ai_mode: demo` from `/health`). Stored insights are
tagged `mock-local`.

**Provider interface.** `app/ai/base.py` defines a small `LLMProvider` protocol —
`complete(*, system, prompt, max_tokens) -> LLMResponse` — and `build_provider()`
picks the implementation from `LLM_PROVIDER`: `mock`, `anthropic` or `openai`
(plain HTTP via httpx), or `bedrock` (optional `boto3` extra). Services depend on
the protocol, never on a concrete client, so the demo, the tests and a real
model share exactly one code path.

**Prompt grounding.** `app/ai/prompts.py` renders one context per incident: the
recorded fields plus a bounded window of timeline notes (`LLM_MAX_NOTES`,
`LLM_MAX_NOTE_CHARS`, `LLM_MAX_CONTEXT_CHARS`, shortened with an explicit
marker). The system rules forbid inventing causes, owners or outcomes, require
concrete details (components, error codes, limits, workarounds), force the
wording to mirror the real status — `mitigated`/`resolved` only when the status
or a note says so — and require separating workarounds from permanent fixes.

**Schema validation.** A reply is parsed as JSON and validated against the
Pydantic schema for its kind (`SummaryPayload`, `RootCausePayload`) before
anything is written. Bad JSON or a shape mismatch is an `LLMError`, then a
stored `failed` insight and a 502 — never a half-valid row rendered in the UI.

**Timeouts and retries.** Each call is bounded by `LLM_TIMEOUT_SECONDS` and is
retried at most `LLM_MAX_RETRIES` times (default 1), and only for retryable
failures: timeouts, 5xx and 408/409/425/429. A missing key or an unknown
provider fails immediately. One structured log line per call records provider,
model, attempts, latency and token counts — never prompts or keys.

**The mock provider.** `app/ai/mock.py` reads the rendered prompt the way a model
would, extracts the incident's real details (error codes, components, memory
limits, quoted notes) and assembles a deterministic reply stamped with the demo
label, with `confidence: 0.0` on root causes. It powers the public demo and every
backend test, so transport, grounding, validation and storage are all exercised
without network access.

**Optional local real-model use.** To use a real model locally, set
`LLM_PROVIDER` and the key in your own `.env`. The public demo runs in demo mode.

## Tech stack

| Area | Choice | Why |
|---|---|---|
| Backend | Python 3.12, FastAPI | Typed request/response models, cheap to test with `TestClient` |
| ORM | SQLAlchemy 2 + Alembic | Explicit transactions, migrations checked into the repo |
| Validation | Pydantic v2 / pydantic-settings | Same models validate the API and the LLM replies |
| Database | SQLite locally, Postgres 16 in Docker | Zero setup to demo, a real database when containerised |
| Frontend | React 18, TypeScript, Vite | Fast dev loop, typed API client |
| Data fetching | TanStack Query | Cache invalidation after mutations without hand-rolled state |
| Styling | Plain CSS | One stylesheet, no build-time design system to explain |
| Tests | pytest (+ `TestClient`), vitest + Testing Library | Backend behaviour and the demo-badge rendering |
| Tooling | ruff, tsc, Docker Compose, GitHub Actions | Lint, types, reproducible stack, CI on every push |

## Run locally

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

`backend/.env` is optional: everything has a working default, and
`LLM_PROVIDER=mock` needs no key at all — that is the mode the public demo runs
in. A real model is a personal, local-only choice: set `LLM_PROVIDER` to
`anthropic` or `openai` and put your own key in `backend/.env`. Nothing in the
deployed stack reads such a key.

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

## Run with Docker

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

For the public deployment, use the production file instead —
`docker compose -f docker-compose.prod.yml up -d --build`. It publishes only
port 80, keeps the API and Postgres off the host, sets `ENVIRONMENT=production`
(so the API refuses the development database password), and ships api/web logs to
CloudWatch. [`docs/deploy-aws.md`](docs/deploy-aws.md) is the step-by-step.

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
cd backend && .venv/Scripts/python.exe -m pytest        # 112 tests, includes the offline guard
cd backend && .venv/Scripts/python.exe -m ruff check .
cd frontend && bun run test                             # vitest + Testing Library
cd frontend && bun run typecheck && bun run build
```

The backend suite is offline by construction: `tests/conftest.py` installs an
autouse guard that blocks every httpx transport and every non-loopback socket
connect, and `tests/test_network_guard.py` asserts that guard is really in
place. A test that tried to reach a real provider would fail loudly instead of
passing by accident. Everything runs against an in-memory SQLite database
created per test.

CI (`.github/workflows/ci.yml`) runs the same commands on every push to `main`
and on pull requests: ruff + pytest with `LLM_PROVIDER=mock`, then the frontend
typecheck, tests and production build. A migrations job upgrades a fresh
Postgres service container and runs `alembic check`, so a model change without a
migration fails the build (the SQLite version of that check is in the backend
suite). A final job validates `docker-compose.yml` and builds both images.

## Design decisions

- **One current insight per kind.** A unique constraint on
  `(incident_id, kind)` plus an upsert in the service means "the summary" is a
  single row that gets replaced, not an ever-growing history. The API answers
  201 when it creates and 200 when it replaces. A `pending` row older than
  `LLM_TIMEOUT_SECONDS x (LLM_MAX_RETRIES + 1) + 30s` is treated as abandoned
  and taken over, and a lost first-insert race (`IntegrityError` on the unique
  constraint) is reconciled by reloading the row the winning request committed.
- **Insights are rows, not a response.** Storing them makes the panel
  reproducible, inspectable and deletable, and keeps the UI honest about what
  the model saw at that moment.
- **Validate model output like any other input.** Provider replies go through
  Pydantic before they touch the database; invalid output is a 502 with a
  request ID, never malformed JSON on the page.
- **Validate before the database rejects it.** A PATCH checks the timeline in
  the service (`started_at` never after `resolved_at`, and at most five minutes
  ahead of now for clock skew) and answers 422 with a stable code; any
  `IntegrityError` that still escapes a write is logged and returned as a 409
  conflict body rather than a 500.
- **Prompt grounding over clever prompting.** The prompt carries the incident
  fields plus a bounded, truncated window of notes, and instructs the model not
  to claim mitigation without evidence. The budget charges the whole rendered
  note line (timestamp and author included), keeps a note that exactly fits, and
  only marks `notes_truncated` when something was really dropped. The mock reads
  that same rendered prompt, so the demo exercises the real plumbing rather than
  a shortcut.
- **Timeout plus one retry.** A single `LLM_TIMEOUT_SECONDS` bound and
  `LLM_MAX_RETRIES=1` keep a slow provider from holding a request open; each
  call logs exactly one line so latency and token usage are visible.
- **Idempotent seeding.** Demo data is keyed on deterministic titles, so
  reseeding never duplicates rows, hand-deleted incidents come back, and
  user-created incidents are untouched.
- **Structured logging with request IDs.** Middleware assigns or propagates
  `X-Request-ID`, logs one JSON line per request, and echoes the ID in error
  bodies — enough to follow a failure without a logging stack.
- **Rate limits sized for one server.** The budgets are an in-memory sliding
  window inside the API process, keyed by client IP. `X-Forwarded-For` is only
  honoured when `TRUSTED_PROXY=true` (compose sets it, because nginx overwrites
  the header with the address it actually saw); with several uvicorn workers
  each worker keeps its own counters, so a real multi-worker deployment needs a
  shared store such as Redis or a limiter at the API gateway. Writes are
  budgeted, reads are not: insight generation gets 10 a minute, other writes 60,
  and every refusal is `429` with `Retry-After` and a structured log line.
- **Boring infrastructure.** SQLite for local runs, Postgres only via a driver
  extra; the same image runs both. Healthchecks at every layer make
  `docker compose up` deterministic instead of "wait and retry". The detail
  endpoint eager-loads notes only for `?include=notes`, so the common read stays
  a single statement.

## Security and cost notes

- **Demo mode, always.** The deployed stack pins `LLM_PROVIDER=mock` and passes
  no key, so the public demo cannot call a paid model. Every AI panel carries the
  "Demo mode: sample AI output" badge, and the real-provider path (with its
  tests) stays available for local use only.
- **Small public surface.** Only nginx publishes a port — 80, plus 443 if Caddy
  is in front. The API and Postgres are reachable only inside the Compose
  network; Postgres publishes no port at all.
- **Containers run unprivileged.** The API runs as uid 10001, nginx as uid 101
  (`nginxinc/nginx-unprivileged`) on port 8080, both with `no-new-privileges`,
  both base images pinned to patch releases.
- **No secret in git.** The production `.env` exists only on the instance, mode
  600, created from `.env.prod.example`. CI never receives it. The instance role
  can do exactly one thing: write to `/beacon/api` and `/beacon/web`.
- **The database password is checked.** With `ENVIRONMENT=production` the API
  refuses to start on the development default and explains why in one line,
  instead of serving a demo on a guessable password.
- **Abuse limits.** Writes are rate limited per client IP — 10 insight
  generations and 60 other writes a minute — reads are free, and each refusal is
  a logged `429` with `Retry-After`. The counters are per process, so this is a
  demo-shaped control, not a WAF.
- **No auth, by design.** Every visitor can read and write every incident and
  `author` is free text. That is the demo; it is stated here and in the API docs.
- **Bounded logs.** Request logs go to CloudWatch with 7-day retention; Postgres
  logs stay in a capped `json-file` (10 MB × 3) so the disk cannot fill.
- **Backups are simple and honest.** A nightly `pg_dump` on the box, kept for 14
  days, restorable with a documented command. It survives a bad migration, not a
  lost instance — copy dumps off the instance (or move to a managed database)
  before calling it production-grade.
- **Cost.** About $4/month inside the 12-month free tier and about $12/month
  after it, dominated by the instance and the public IPv4 address; CloudWatch at
  this volume is cents. The deploy guide lists every line item and every resource
  to delete, because the cheapest bill is a deleted resource.

## Limitations

- **Rate limits are per process and in memory.** Each worker, and each
  container, keeps its own counters, so several of them multiply the effective
  budget; a real deployment needs Redis or a limiter at the API gateway. The
  counters reset on restart, and `TRUSTED_PROXY` must stay off unless a proxy in
  front overwrites `X-Forwarded-For`.
- **Generation is synchronous.** A request holds its connection until the
  provider answers, and a worker that dies mid-call leaves a `pending` row until
  the stale threshold lets the next request take it over.
- **SQLite is still the default locally.** CI runs migrations and the drift
  check on Postgres, but local SQLite enforces fewer constraints and does not
  match Postgres planner behaviour.
- **The demo only ever runs the mock provider.** Output is grounded in the
  recorded fields and always labelled; it is not a model's analysis, and no LLM
  key is read by the deployed stack.
- **No auth or tenancy.** `author` is free text and every client can see and
  write every incident, which is deliberate for a public demo.
- **One fixed limit window.** A 60 second sliding window with separate insight
  and write budgets; no burst allowance and no per-route tuning beyond that.

## Future work

- **Real-provider evaluation.** The mock shows the plumbing; the next step is a
  scored evaluation set of seeded incidents to compare prompts and models, with
  token-usage reporting per insight.
- **Streaming insights.** SSE for token-by-token output, with the stored row
  written once the stream completes.
- **Auth and per-user data.** Accounts, ownership of incidents, and audit
  trails — `author` is free text today on purpose.
- **Search.** SQLite `LIKE` is fine for 50 incidents; full-text search or
  Postgres `tsvector` for real volume.
- **Lifecycle automation.** Auto-open/postmortem documents, SLA timers and
  Slack/PagerDuty ingestion.
- **Better failure UX.** Queue insight generation so a provider outage never
  affects incident CRUD, and surface retry state in the panel.
- **Deeper tests.** Playwright for the detail flow, contract tests for the
  OpenAPI schema, and Postgres in CI rather than SQLite only.
