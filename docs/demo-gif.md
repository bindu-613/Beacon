# Recording the demo GIF

`scripts/record_demo.py` drives the running app with Playwright and writes:

- `docs/demo.gif` — a 25–30 second walkthrough
- `docs/images/incident-list.png`, `docs/images/incident-detail.png`,
  `docs/images/ai-insights.png` — three still screenshots

It is documentation tooling: the app never imports it, and its dependencies are
in `scripts/requirements.txt` rather than the backend's runtime dependencies.

## Install

A dedicated virtual environment keeps these packages out of `backend/.venv`:

```bash
cd scripts
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt   # Windows
# source .venv/bin/activate && pip install -r requirements.txt  # macOS / Linux
.venv/Scripts/python.exe -m playwright install chromium
```

If the Chromium download is blocked, the script falls back to an installed
Chrome or Edge (`--channel chrome` or `--channel msedge`).

## Run

Start the stack first, then record against it:

```bash
docker compose up --build -d
docker compose exec api python -m app.seed --reset
scripts/.venv/Scripts/python.exe scripts/record_demo.py
```

Against the free-tier deployment (it polls `/health` for up to 120 seconds
before recording, so a sleeping service can wake first):

```bash
scripts/.venv/Scripts/python.exe scripts/record_demo.py \
  --url https://beacon-web-xxxx.onrender.com
```

Useful flags: `--output`, `--stills`, `--width` (default 1000), `--colors`
(default 128), `--fps` (default 10), `--health-timeout`.

## What it does to the data

The script opens the seeded PostgreSQL connection-pool incident, clears any
insights on it so the panel starts empty apart from the summary it generates,
adds one note, and creates one incident titled `Checkout latency spike`. When it
finishes — including after an error — it deletes the note, the incident and the
insights it created, and it removes the same leftovers from an interrupted
earlier run before starting. Repeated runs therefore record the same screens.

## Size

The GIF must stay under 4 MB. The script starts at 1000 px wide with 128
colours and, if the file is larger, moves to a shared palette, fewer colours,
a narrower image or every second frame; it prints every setting it had to
change. All frames are 1280×720 at device scale factor 1 before that resize.
