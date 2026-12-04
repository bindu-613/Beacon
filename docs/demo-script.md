# Beacon demo script (2 minutes)

The click path to show Beacon in an interview. Open the live URL before you
start, and have a second tab on CloudWatch Logs Insights → `/beacon/api`.

**Setup (before the call):** open the app, resize the window to a laptop width,
and note the request ID workflow below. If the demo data was changed by a
visitor, reseed with
`docker compose -f docker-compose.prod.yml exec api python -m app.seed --reset`.

---

### 0:00 — What it is (15s)

> "Beacon is an incident tracker: incidents, a timeline of what responders did,
> and an AI insights layer. It's a React frontend over a FastAPI API on Postgres,
> deployed on one EC2 instance with Docker Compose."

Point at the **Demo mode: sample AI output** badge.

> "The public demo runs an offline mock provider. Same prompt, same validation,
> same storage as a real model — no API key on the server, so it costs nothing
> and cannot leak."

### 0:15 — The list (20s)

- Show the four stat cards: total, open, sev1–2, recent activity.
- Type `memory` in search. "Server-side filtering plus pagination; 51 seeded
  incidents."
- Change status to **open**. "Filters compose and live in the query string, so a
  view is shareable."

### 0:35 — One incident (25s)

Open the first sev1 incident.

- Timeline: "Notes are append-only for the flow, editable in place, and every
  write bumps the incident's `updated_at`, so 'last activity' is honest."
- Point at the resolved duration ("Resolved after 13h 56m"): "Computed on the
  server from the timestamps, not in the browser."

### 1:00 — The insights (30s)

- Press **Regenerate** on the summary. Result appears with
  `sample output · mock-local`.
- "It quotes the real error code and component from the description, and the
  confidence meter on root cause sits at 0 with a caveat: the mock never claims
  a cause it wasn't given."
- Add a note (`Rolled back the 2.4.1 deploy`), then regenerate again.
  "The new note changes the output — that's the prompt being rebuilt from the
  record, not a canned string."

### 1:30 — The engineering (25s)

- **Observability:** devtools → Network → the note request → `x-request-id`.
  Switch to CloudWatch, run:

  ```
  fields @timestamp, message, request_id, status_code, path
  | filter request_id = "<paste>"
  ```

  "One JSON line per request, shipped by the awslogs driver to a 7-day log
  group; the ID is in the response header and in every error body."
- **Safety rails:** "Writes are rate limited per client IP — 10 insight
  generations a minute — with a 429, `Retry-After` and a logged event. Reads and
  `/health` are never budgeted."
- **Deploy:** "One compose file, only nginx publishes a port, Postgres never
  leaves the Docker network, both containers run non-root, and the API refuses
  the development database password in production."

### 1:55 — Close

> "Deliberate limits: no auth, in-memory rate limits (per process), synchronous
> generation, and Postgres on the same box — fine for a demo, and each one is
> the first thing I'd change for a real deployment."

---

## Likely follow-up questions

| Question | Short answer |
|---|---|
| Why one EC2 instance? | A demo with one user at a time does not need a load balancer; RDS and ECS would add ~$30/month and more moving parts to explain. |
| What breaks first at scale? | The in-memory rate limiter and the synchronous insight request. Next step: Redis-backed limits and a queue. |
| Where are the secrets? | One gitignored `.env` on the server, mode 600. No LLM key exists anywhere in the deployment. |
| How do you know it is up? | Container healthchecks at every layer, `/health` probing the database, and a CloudWatch 5xx alarm. |
| What if the instance dies? | A nightly `pg_dump` on the box plus a documented restore. For a real system: managed Postgres with point-in-time recovery, and dumps copied to S3. |
| How is it rebuilt? | `git pull && docker compose -f docker-compose.prod.yml up -d --build`; migrations run in the API's entrypoint. |
