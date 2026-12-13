# Test plan

How Beacon is tested, what each layer is for, and how to run it. Numbers here
come from runs on the current `main`; update them when the suites change.

## Scope

In scope:

- The FastAPI backend: incidents, notes, AI insights, `/health`, validation,
  error bodies, request IDs and the rate limiter.
- The React frontend as a user sees it through nginx: list, filters, search,
  detail, timeline notes, status and severity changes, reporting an incident,
  and the AI insight panels in demo mode.
- The deployment glue that tests can reach: the Docker images, compose, the
  E2E-only reset route and the Render configuration (by static checks).

Out of scope for now:

- Real LLM providers. Every suite runs against the offline mock; the unit
  suite blocks network access so a real call fails instead of passing.
- Load and performance (Phase 2), AI output quality (Phase 3), security
  scanning and accessibility (Phase 4).
- Browsers other than Chromium, and mobile layouts.
- The live Render deployment. Nothing here sends traffic to it.

## Risks this plan targets

| Risk | Where it would show | Covered by |
|---|---|---|
| A response field is renamed or dropped and the UI breaks | API shape | Contract models with `extra="forbid"` in `backend/tests_api/contracts.py` |
| Validation lets bad data in, or rejects good data | 422 bodies | Unit tests per schema; contract tests per field |
| Errors lose their request ID, so a support ticket cannot be traced | Error bodies, `X-Request-ID` | `assert_error` checks the body ID equals the header on every error test |
| The rate limiter blocks normal use, or can be bypassed | 429s | Unit tests (`tests/test_rate_limit.py`) and HTTP tests (`tests_api/test_rate_limit_http.py`) |
| Demo output is presented as a real model answer | Insight panel | Unit test of the badge; e2e checks the `Demo mode: sample AI output` label and the `mock-local` footer |
| A test-only reset route ships to production | Deployment | Route mounted only with `E2E_MODE=1`, refused in production, absent from OpenAPI, and a test that `render.yaml` and `docker-compose.prod.yml` never set it |
| A user flow breaks while every unit test passes | Browser | Playwright suite against the real stack |
| Migrations drift from the models | Startup on Render | `tests/test_migrations.py` and the CI `alembic check` job |

## The test pyramid for this project

| Layer | Where | Count | Runs against | Time |
|---|---|---|---|---|
| Unit and in-process API | `backend/tests/` | 140 | App in process, in-memory SQLite, network blocked | ~7 s |
| Script tests | `scripts/tests/` | 16 | Pure Python | ~1 s |
| Frontend unit | `frontend/src/**/*.test.ts(x)` | 8 | jsdom | ~15 s |
| API contract over HTTP | `backend/tests_api/` (`-m api`) | 34 | Running compose stack, Postgres | ~17 s |
| End to end | `e2e/tests/` | 13 | Browser → nginx → API → Postgres | ~14 s |

Why each thing sits where it does:

- **Business rules and validation are unit tests.** They are fast, run
  offline, and can reach states that are awkward over HTTP (a provider that
  times out, a reply that is not JSON, a clock moved past the rate-limit
  window).
- **Contract tests check what a client can see.** They use real HTTP, real
  Postgres and the real middleware order, and they do not import the app's own
  schemas: the expected shapes are written separately, so a change to a schema
  cannot silently change the test too.
- **End-to-end tests cover user flows only.** One test per flow a user cares
  about, not one per validation rule, so the slowest layer stays small. They
  check that the pieces work together: the nginx proxy, the React Query cache
  refreshing after a write, and the demo label being visible.

## How to run each layer

Unit and script tests:

```bash
cd backend
.venv/Scripts/python.exe -m pytest                         # add --cov for coverage
.venv/Scripts/python.exe -m pytest ../scripts/tests -p no:cacheprovider

cd ../frontend
bun run test                                              # bun run coverage for coverage
```

Contract and end-to-end tests need the stack. The `-p beacon-e2e` project
name gives it its own database volume, so the reset route never touches your
dev data. `docker-compose.test.yml` turns on `E2E_MODE` and, by default, turns
the rate limits off.

```bash
# API contract tests: start the stack with the default limits on
RATE_LIMIT_WRITE_REQUESTS=60 RATE_LIMIT_INSIGHT_REQUESTS=10 \
  docker compose -p beacon-e2e -f docker-compose.yml -f docker-compose.test.yml up -d --build --wait
cd backend && .venv/Scripts/python.exe -m pytest tests_api -m api -rs

# End-to-end: restart the API with the limits off
docker compose -p beacon-e2e -f docker-compose.yml -f docker-compose.test.yml up -d --wait api
cd e2e && npm ci && npx playwright install chromium && npx playwright test

# Clean up
docker compose -p beacon-e2e -f docker-compose.yml -f docker-compose.test.yml down -v
```

`API_BASE_URL` (default `http://127.0.0.1:8010`) and `E2E_BASE_URL` (default
`http://127.0.0.1:8080`) point the suites elsewhere. The contract suite
refuses a non-loopback target unless `API_TESTS_ALLOW_REMOTE=1`.

## Rate limiting: what is verified

The limiter already existed (`backend/app/core/rate_limit.py`,
`RateLimitMiddleware` in `backend/app/middleware.py`). Its settings:

| Variable | Default | Meaning |
|---|---|---|
| `RATE_LIMIT_WINDOW_SECONDS` | `60` | Length of the sliding window |
| `RATE_LIMIT_WRITE_REQUESTS` | `60` | POST/PUT/PATCH/DELETE per client address per window, except insight generation |
| `RATE_LIMIT_INSIGHT_REQUESTS` | `10` | `POST /api/v1/incidents/{id}/insights` per client address per window |
| `TRUSTED_PROXY` | `false` | Take the client address from `X-Forwarded-For` instead of the socket |
| `TRUSTED_PROXY_HOPS` | `0` | Which entry, counted from the right: `0` is the last one; each extra trusted proxy in the chain adds one |

A limit of `0` turns that bucket off. Reads and `/health` are never limited.
Counters live in the API process, so each worker has its own.

The HTTP tests check, against the running stack:

- the request after the budget gets `429`, `code: "rate_limited"`, a
  `request_id` that matches `X-Request-ID`, and a `Retry-After` between 1 and
  the window, which is also quoted in the message;
- reads and `/health` still answer `200` for a client that is limited;
- another client address keeps its own budget;
- insight generation has its own budget, separate from other writes;
- prepending addresses to `X-Forwarded-For` does not buy a new budget.

Unit tests in `tests/test_client_address.py` cover the hop count: 0, 1 and 2
hops on a three-proxy chain, a forged leftmost entry, a missing header, a
header shorter than the hop count, invalid entries (fall back to the socket
address), IPv6 normalisation, and the middleware budgeting two visitors
behind the same proxies separately.

Each test claims its own address through `X-Forwarded-For` (the API trusts it
behind compose), so budgets never leak between tests. The requests that spend
a budget target random incident IDs, so they answer 404 and leave no rows. The
tests read the limits from the same variables the stack uses, and skip with a
reason when a bucket is `0`.

**Open question about Render.** The chain there is browser → Render edge →
nginx → Render edge → API, so the browser is not the last
`X-Forwarded-For` entry. nginx now appends to the header instead of replacing
it, and `TRUSTED_PROXY_HOPS` picks the right entry, but the correct count for
Render can only be read from its logs. `docs/deploy-render.md` describes the
check with `RATE_LIMIT_DEBUG`. Until it is done, `render.yaml` uses generous
limits (600 writes and 120 insights a minute).

## Test data strategy

- **Unit tests:** a new in-memory SQLite database for every test, built from
  the models. Nothing is shared.
- **End-to-end:** an auto fixture calls `POST /api/v1/__e2e__/reset` before
  every test, which wipes the database and reseeds the same 50 incidents with
  a fixed random seed. The route exists only with `E2E_MODE=1`.
- **Unique names everywhere they matter:** both HTTP suites create their own
  incidents with a random suffix (`Searchable ledger outage 3f9c1a2b`) and
  assert on those, scoped by search or a unique `service`. Only a few
  assertions use the seed directly (the page of 25, the total of 50), and the
  reset makes those exact.
- **The contract suite never resets.** It only reads what it created, so it
  can run against a stack that has other data in it.

## Flaky tests

Prevention:

- No fixed sleeps. Playwright waits through auto-retrying `expect`, the
  `data-status` attribute on insight cards, and `waitForResponse` for the
  regenerate call.
- Selectors are roles and labels where they are unique, and `data-testid`
  otherwise. No CSS-structure selectors.
- Every e2e test starts from the same data and runs on one worker, because
  the reset is global.
- Rate-limit tests own their budget by address, so test order does not matter.

Detection: `scripts/flaky_check.py` runs a command N times and compares the
JUnit outcome of each test.

```bash
python scripts/flaky_check.py --runs 5 --cwd e2e -- npx playwright test
python scripts/flaky_check.py --runs 5 --cwd backend -- .venv/Scripts/python.exe -m pytest tests -p no:cacheprovider
```

It prints a table of tests whose outcome changed and exits 1 if any did.
Current result: the Playwright suite over 5 runs, 0 flaky; it also passed 39
of 39 with `--repeat-each=3`.

Handling: Playwright retries once in CI only, and a test that passes on retry
is listed as **flaky** in the report, not counted as a clean pass. A flaky
test is fixed or quarantined with `test.fixme` and a linked issue. It is not
left retrying.

## Coverage

| Suite | Lines | Notes |
|---|---|---|
| Backend unit (`pytest --cov`) | 92% (91% with branches) | `app/` only |
| Frontend unit (`bun run coverage`) | 17% | Only components with unit tests; pages are covered by the e2e suite, which is not counted here |

Coverage is reported, not used as a gate. It shows untested code; it does not
prove that the tested code is right.

## Continuous integration

`.github/workflows/ci.yml` runs on every push to `main` and on pull requests:

| Job | What it runs |
|---|---|
| `backend` | ruff, the unit suite with coverage (table in the job summary), the flaky-checker tests |
| `frontend` | typecheck, unit tests with coverage (table in the job summary), production build |
| `migrations` | `alembic upgrade head` on Postgres, then `alembic check` |
| `api-contract` | Compose stack with the default rate limits, then `pytest tests_api -m api`; uploads results and API logs on failure |
| `e2e` | Compose stack with rate limits off, then Playwright; uploads the HTML report, traces and stack logs on failure |
| `docker` | Validates the compose file and builds both images |

`Jenkinsfile` runs the same stages (install, lint, unit, API contract, e2e)
with the same compose override, limits and artifacts. It mirrors the Actions
workflow but **has not been run on a Jenkins server**.

## Known gaps

- Python has no static type checker configured; `ruff` covers lint only.
- The e2e suite runs on Chromium only.
