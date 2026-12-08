# Deploy Beacon on Render (free tier)

This guide deploys the demo as **two free Docker web services** on Render:

- `beacon-api` — the FastAPI backend, SQLite on `/tmp`, seeded on first start
- `beacon-web` — nginx serving the built React app and proxying `/api` and `/health`

It costs nothing. The demo runs in `LLM_PROVIDER=mock` mode, so **no LLM API key is
required or used** anywhere in this guide.

## Before you start

1. Push this repository to GitHub (Render deploys from a Git repo).
2. Create a Render account at <https://render.com>. Render may ask for a payment
   card even on the free plan; if it does, read the prompt carefully and check
   whether it is only a verification hold or an actual charge before continuing.
   You do not need to enter a card to follow this guide if Render lets you skip
   it; if it will not, stop and decide whether you are comfortable proceeding.
3. Make sure the latest commit is on `main` and CI is green.

## Deploy order (important)

Render needs the API's public URL before the web service can proxy to it, and the
web service's public URL before the API can allow it through CORS. Deploy in this
order:

1. Deploy the API first.
2. Copy the API's public URL.
3. Set `BACKEND_URL` and `BACKEND_HOST` on the web service and deploy it.
4. Copy the web service's public URL.
5. Put that URL into the API's `CORS_ORIGINS` and redeploy the API.

## Step 1 — Deploy the API service

1. In the Render dashboard, click **New +** → **Blueprint**.
2. Connect your GitHub account and select the Beacon repository.
3. Render reads `render.yaml` and shows two services. Click **Apply**.
4. Wait for `beacon-api` to finish its first build and deploy. The first deploy
   takes a few minutes while the image builds.
5. Open the `beacon-api` service page. Its public URL looks like
   `https://beacon-api-xxxx.onrender.com`.
6. Go to **Environment** and confirm these values (they come from `render.yaml`):
   - `ENVIRONMENT=production`
   - `DATABASE_URL=sqlite:////tmp/beacon.db`
   - `LLM_PROVIDER=mock`
   - `SEED_ON_START=true`
   - `TRUSTED_PROXY=true`
7. Copy the API URL — you need it for the web service.

## Step 2 — Configure and deploy the web service

1. Open the `beacon-web` service page.
2. Go to **Environment** and set:
   - `BACKEND_URL` = the API URL from Step 1, with **no trailing slash**
     (e.g. `https://beacon-api-xxxx.onrender.com`)
   - `BACKEND_HOST` = the host only
     (e.g. `beacon-api-xxxx.onrender.com`)
3. Click **Save Changes**, then **Manual Deploy** → **Deploy latest commit**.
4. Wait for the build to finish. The web service's URL looks like
   `https://beacon-web-xxxx.onrender.com`.

## Step 3 — Finish CORS on the API

1. Open the `beacon-api` service page → **Environment**.
2. Set `CORS_ORIGINS` to a JSON array containing the web service's URL:
   `["https://beacon-web-xxxx.onrender.com"]`
3. Click **Save Changes**, then **Manual Deploy** → **Deploy latest commit**.

## Step 4 — Verify

Open the web service URL in a browser and run through the smoke test below.

### Smoke test

- [ ] `https://beacon-api-xxxx.onrender.com/health` returns `200` with
      `status: ok`, `database: ok`, `ai_mode: demo`, `llm_provider: mock`.
- [ ] The incident list loads and shows 50 incidents.
- [ ] Opening an incident shows its timeline notes.
- [ ] Clicking **Regenerate** on an insight produces a result and the
      **Demo mode: sample AI output** badge is visible.
- [ ] Adding a note succeeds and appears in the timeline.

## How it works on Render

**Cold starts.** Free web services sleep after about 15 minutes of no traffic.
The first request after sleep wakes the container; the API also re-runs its
migrations and (only if the database is empty) the seed. Expect the first load
to take **up to about a minute**. The frontend shows
"The demo server is waking up, this can take up to a minute." after 4 seconds.

**Ephemeral data.** Render's free tier has no persistent disk for this setup, so
`/tmp/beacon.db` is recreated when a service restarts or redeploys. The startup
path always runs `alembic upgrade head` and then seeds 50 incidents only when the
`incidents` table is empty, so a restart reseeds automatically. Data you create
while clicking around is lost on the next restart — that is expected for a demo.

**Free hours.** Free web services include a monthly allowance of runtime hours.
Two always-on-ish services can use that allowance quickly; if you are not actively
demoing, let them sleep. **Do not run an uptime pinger against both services** —
it keeps them awake, burns the free hours, and can get the services suspended.

## Teardown

To take everything down:

1. Render dashboard → each service → **Settings** → **Delete Service**.
2. Confirm deletion for both `beacon-api` and `beacon-web`.
3. No database or disk exists to clean up, because storage is ephemeral.

## Troubleshooting

**Build failures.** Open the failed deploy's **Logs** tab. For the API, check
that `pip install ".[postgres]"` and the Alembic migration step succeeded. For
the web, check that `bun install --frozen-lockfile` and `bun run build`
succeeded. A changed lockfile without a matching `bun.lock` update is the most
common cause.

**Port binding errors.** The API reads `PORT` (Render sets it, default 8000 in
the image). The web container listens on `${PORT}` via nginx envsubst. If you see
"bind: address already in use" or "invalid port", check that `PORT` is set and
numeric in the service's environment.

**CORS errors in the browser console.** `CORS_ORIGINS` on the API must be a
JSON array containing the web service's exact origin, including `https://` and
with no trailing slash, e.g. `["https://beacon-web-xxxx.onrender.com"]`. After
changing it, redeploy the API. The browser's origin and the value must match
character for character.

**502 from the web service while the API wakes.** The first request after sleep
can take up to a minute. The nginx proxies have a 90 second timeout; if the API
has not answered by then, you get a 502. Wait and retry rather than redeploying.
If it persists, check the API's logs for a migration or seed error.

**SQLite permission errors.** The API runs as a non-root user and writes to
`/tmp/beacon.db`. `/tmp` is world-writable in the image. If you see
"unable to open database file" or "readonly database", confirm `DATABASE_URL` is
`sqlite:////tmp/beacon.db` (four slashes) and that you did not change the image's
user. A path under the app directory will fail because that directory is owned
by the non-root user only where the Dockerfile chowned it.
