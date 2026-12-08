#!/usr/bin/env python3
"""Record a short walkthrough of Beacon as docs/demo.gif plus three stills.

Documentation tooling only: the application never imports this module, and its
dependencies live in scripts/requirements.txt so the runtime image stays small.

The run is deterministic and repeatable. Before recording it removes any
incidents, notes and insights a previous recording left behind, works on one
known seeded incident (the Postgres connection-pool scenario), and deletes
everything it created when it finishes, including after a failure.

Examples:
    python scripts/record_demo.py
    python scripts/record_demo.py --url https://beacon-web-xxxx.onrender.com
"""

from __future__ import annotations

import argparse
import io
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent

#: The seeded incident the walkthrough opens; the seed gives it three notes.
TARGET_QUERY = "Postgres connection pool"
#: Values written into the app during the recording, used to find leftovers.
DEMO_INCIDENT_TITLE = "Checkout latency spike"
DEMO_REPORTER = "demo.recorder@example.com"
DEMO_NOTE_AUTHOR = "demo@beacon"
DEMO_NOTE = "Rolled back 2.4.1; p95 recovered."

MAX_GIF_BYTES = 4_000_000
VIEWPORT = {"width": 1280, "height": 720}


# --------------------------------------------------------------------------- #
# HTTP helpers (stdlib only: the recorder should not need requests)
# --------------------------------------------------------------------------- #


def api(url: str, method: str = "GET", payload: dict | None = None, timeout: float = 30):
    body = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(
        url,
        data=body,
        method=method,
        headers={"content-type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise


def wait_for_health(base_url: str, timeout: float) -> dict:
    """Free-tier hosts sleep; poll /health before touching the page."""
    deadline = time.monotonic() + timeout
    detail = "no attempt made"
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"{base_url}/health", timeout=15) as response:
                status = response.status
                body = json.loads(response.read() or b"{}")
            detail = f"status {status}"
            if status == 200 and body.get("status") == "ok":
                return body
        except Exception as exc:  # noqa: BLE001 - any failure just means "not yet"
            detail = str(exc)
        time.sleep(3)
    raise SystemExit(
        f"{base_url}/health was not ready within {timeout:.0f}s ({detail}).\n"
        "Is the stack running? Try: docker compose up --build -d"
    )


def find_target_incident(api_url: str) -> dict:
    page = api(f"{api_url}/incidents?q={urllib.parse.quote(TARGET_QUERY)}&limit=50")
    items = [item for item in page["items"] if TARGET_QUERY in item["title"]]
    if not items:
        raise SystemExit(
            "The seeded incident was not found. Load the demo data first:\n"
            "  docker compose exec api python -m app.seed --reset"
        )
    return items[0]


def remove_leftovers(api_url: str, target: dict) -> list[str]:
    """Delete what an interrupted earlier recording may have left behind."""
    removed: list[str] = []

    stale = api(f"{api_url}/incidents?q={urllib.parse.quote(DEMO_INCIDENT_TITLE)}&limit=100")
    for item in stale["items"]:
        if item["title"] == DEMO_INCIDENT_TITLE and item["reporter"] == DEMO_REPORTER:
            api(f"{api_url}/incidents/{item['id']}", method="DELETE")
            removed.append(f"incident {item['id']}")

    notes = api(f"{api_url}/incidents/{target['id']}/notes?limit=100")
    for note in notes["items"]:
        if note["author"] == DEMO_NOTE_AUTHOR:
            api(f"{api_url}/incidents/{target['id']}/notes/{note['id']}", method="DELETE")
            removed.append(f"note {note['id']}")

    # Start from a known insight state so "Regenerate" is the visible action.
    for insight in api(f"{api_url}/incidents/{target['id']}/insights"):
        api(f"{api_url}/incidents/{target['id']}/insights/{insight['id']}", method="DELETE")
        removed.append(f"insight {insight['id']}")

    return removed


def delete_created(api_url: str, state: dict) -> list[str]:
    """Remove only the rows this run created, whatever happened on the way."""
    removed: list[str] = []
    target_id = state["target_id"]
    # The start of the run cleared this incident's insights, so anything present
    # now was generated during the recording (both panels, including the one the
    # UI created for root cause).
    insight_ids = {insight["id"] for insight in api(f"{api_url}/incidents/{target_id}/insights")}
    insight_ids.update(state.get("insights", []))
    for insight_id in insight_ids:
        api(f"{api_url}/incidents/{target_id}/insights/{insight_id}", method="DELETE")
        removed.append(f"insight {insight_id}")
    if state.get("note_id"):
        api(f"{api_url}/incidents/{target_id}/notes/{state['note_id']}", method="DELETE")
        removed.append(f"note {state['note_id']}")
    if state.get("incident_id"):
        api(f"{api_url}/incidents/{state['incident_id']}", method="DELETE")
        removed.append(f"incident {state['incident_id']}")
    return removed


# --------------------------------------------------------------------------- #
# Frame capture
# --------------------------------------------------------------------------- #


class Recorder:
    """Collects screenshots with the display duration each frame should have."""

    def __init__(self, page, fps: float) -> None:
        self.page = page
        self.step = 1.0 / fps
        self.frames: list[tuple[bytes, float]] = []

    def shot(self, duration: float) -> None:
        png = self.page.screenshot(type="png", animations="disabled")
        self.frames.append((png, max(duration, 0.02)))

    def hold(self, duration: float) -> None:
        """One frame shown for the whole pause, so a static screen stays small."""
        self.shot(duration)

    def burst(self, action, duration: float | None = None) -> None:
        action()
        self.shot(self.step if duration is None else duration)

    def click(self, locator, pause: float = 0.35) -> None:
        self.burst(locator.click, pause)

    def type_into(self, page, locator, text: str, per_char: float = 0.09) -> None:
        locator.click()
        locator.fill("")
        for char in text:
            page.keyboard.type(char)
            self.shot(per_char)

    def scroll(self, page, delta: int, steps: int = 6, per_step: float = 0.11) -> None:
        for _ in range(steps):
            page.mouse.wheel(0, delta // steps)
            self.shot(per_step)

    @property
    def duration(self) -> float:
        return sum(duration for _, duration in self.frames)


def save_still(page, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(path), type="png", animations="disabled")
    return path


def save_element_still(locator, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    locator.screenshot(path=str(path), type="png", animations="disabled")
    return path


def wait_enabled(locator, timeout: float = 30_000) -> None:
    locator.wait_for(state="visible", timeout=timeout)


# --------------------------------------------------------------------------- #
# Storyboard
# --------------------------------------------------------------------------- #


def record(page, rec: Recorder, url: str, stills_dir: Path, state: dict, target_title: str) -> None:
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_selector(".incident-table tbody tr", timeout=90_000)
    rec.hold(1.4)
    save_still(page, stills_dir / "incident-list.png")

    # 1. Stat cards are on screen; filter by severity, reset, then search.
    filters = page.locator(".filters select")
    rec.burst(lambda: filters.nth(0).select_option("sev1"), 0.5)
    page.wait_for_timeout(600)
    rec.hold(0.9)
    rec.burst(lambda: filters.nth(0).select_option(""), 0.4)
    page.wait_for_timeout(400)
    rec.hold(0.4)

    search = page.get_by_placeholder("Title or description…")
    rec.click(search, 0.3)
    rec.type_into(page, search, "pool", per_char=0.11)
    target_row = page.get_by_role("link", name=target_title, exact=True)
    target_row.wait_for(state="visible", timeout=20_000)
    rec.hold(0.9)

    # 2. Open the incident and read the description, metadata and timeline.
    with page.expect_response(
        lambda response: "/api/v1/incidents/" in response.url
        and response.request.method == "GET"
    ):
        rec.burst(target_row.click, 0.4)
    page.wait_for_selector(".timeline", timeout=30_000)
    rec.hold(1.7)
    save_still(page, stills_dir / "incident-detail.png")
    rec.scroll(page, 240, steps=4, per_step=0.12)
    rec.hold(0.6)

    # 3. Regenerate the summary (a summary exists, so the button says so).
    summary_card = page.locator("section.insight-card").filter(has_text="AI summary")
    summary_button = summary_card.get_by_role("button", name="Regenerate")
    wait_enabled(summary_button)
    with page.expect_response(
        lambda response: "/insights" in response.url
        and response.request.method == "POST"
    ) as summary_response:
        summary_button.click()
    summary_response.value.finished()
    page.wait_for_timeout(500)
    wait_enabled(summary_card.get_by_role("button", name="Regenerate"))
    rec.hold(1.9)

    # 4. Analyse the root cause.
    rec.scroll(page, 260, steps=4, per_step=0.12)
    root_card = page.locator("section.insight-card").filter(has_text="Root cause analysis")
    root_button = root_card.get_by_role("button", name="Analyse")
    wait_enabled(root_button)
    with page.expect_response(
        lambda response: "/insights" in response.url
        and response.request.method == "POST"
    ) as root_response:
        root_button.click()
    root_response.value.finished()
    root_card.locator("footer.insight-foot").wait_for(state="visible", timeout=30_000)
    page.wait_for_timeout(400)
    # Bring the result itself on screen before the pause, not just its header.
    rec.scroll(page, 300, steps=5, per_step=0.12)
    rec.hold(1.8)

    # The panel is taller than the viewport, so the still captures the panel
    # itself: demo badge, summary result and the root-cause analysis together.
    # The sticky header would otherwise be painted across the middle of it.
    page.evaluate("document.querySelector('.topbar').style.visibility = 'hidden'")
    save_element_still(page.locator("aside"), stills_dir / "ai-insights.png")
    page.evaluate("document.querySelector('.topbar').style.visibility = ''")

    # 5. Add a timeline note and show it appear.
    note_box = page.get_by_placeholder("What did you just find out?")
    note_box.scroll_into_view_if_needed()
    rec.hold(0.4)
    rec.type_into(page, note_box, DEMO_NOTE, per_char=0.1)
    author = page.get_by_placeholder("your.name")
    rec.type_into(page, author, DEMO_NOTE_AUTHOR, per_char=0.1)
    with page.expect_response(
        lambda response: response.url.endswith("/notes")
        and response.request.method == "POST"
    ) as note_response:
        rec.burst(lambda: page.get_by_role("button", name="Add note").click(), 0.4)
    note = note_response.value.json()
    state["note_id"] = note["id"]
    page.wait_for_selector(f'.timeline-body:has-text("{DEMO_NOTE[:24]}")', timeout=20_000)
    rec.hold(1.6)

    # 6. Report a new incident through the form and land on its page.
    rec.burst(lambda: page.get_by_role("link", name="Report incident").first.click(), 0.5)
    page.wait_for_selector("form.form-grid", timeout=20_000)
    title = page.get_by_label("Title")
    rec.type_into(page, title, DEMO_INCIDENT_TITLE, per_char=0.1)
    rec.burst(lambda: page.get_by_label("Severity").select_option("sev2"), 0.4)
    reporter = page.get_by_label("Reporter")
    rec.type_into(page, reporter, DEMO_REPORTER, per_char=0.1)
    page.get_by_label("Description").fill(
        "Checkout p95 passed 2s after the 2.4.1 rollout and did not recover."
    )
    rec.hold(0.6)

    with page.expect_response(
        lambda response: response.url.endswith("/api/v1/incidents")
        and response.request.method == "POST"
    ) as create_response:
        rec.burst(lambda: page.get_by_role("button", name="Create incident").click(), 0.5)
    created = create_response.value.json()
    state["incident_id"] = created["id"]
    page.wait_for_url(re.compile(r"/incidents/[0-9a-f-]{36}$"), timeout=30_000)
    page.wait_for_selector(f"h1:has-text('{DEMO_INCIDENT_TITLE}')", timeout=20_000)
    rec.hold(2.4)


# --------------------------------------------------------------------------- #
# GIF assembly
# --------------------------------------------------------------------------- #


def load_frames(frames: list[tuple[bytes, float]], width: int) -> tuple[list[Image.Image], list[int]]:
    """Resize frames, merging the durations of the originals they represent."""
    images: list[Image.Image] = []
    durations: list[int] = []
    pending = 0.0
    for png, seconds in frames:
        pending += seconds
        image = Image.open(io.BytesIO(png)).convert("RGB")
        if width != image.width:
            height = round(image.height * width / image.width)
            image = image.resize((width, height), Image.LANCZOS)
        images.append(image)
        # GIF frame durations passed to Pillow are milliseconds.
        durations.append(max(20, round(pending * 1000)))
        pending = 0.0
    return images, durations


def drop_frames(
    frames: list[tuple[bytes, float]], stride: int
) -> list[tuple[bytes, float]]:
    if stride <= 1:
        return frames
    merged: list[tuple[bytes, float]] = []
    for index in range(0, len(frames), stride):
        chunk = frames[index : index + stride]
        merged.append((chunk[0][0], sum(seconds for _, seconds in chunk)))
    return merged


def shared_palette(images: list[Image.Image], colors: int) -> Image.Image:
    """One palette for the whole GIF, sampled across the recording.

    A palette per frame makes every frame look slightly different, which defeats
    Pillow's inter-frame diffing and quadruples the file size.
    """
    step = max(1, len(images) // 8)
    thumbnails = []
    for image in images[::step][:8]:
        thumb_width = 250
        thumbnails.append(
            image.resize(
                (thumb_width, round(image.height * thumb_width / image.width)),
                Image.BILINEAR,
            )
        )
    columns = 4
    rows = (len(thumbnails) + columns - 1) // columns
    sheet = Image.new("RGB", (columns * 250, rows * thumbnails[0].height))
    for index, thumbnail in enumerate(thumbnails):
        sheet.paste(thumbnail, ((index % columns) * 250, (index // columns) * thumbnail.height))
    return sheet.quantize(colors=colors, method=Image.Quantize.MEDIANCUT)


def write_gif(
    frames: list[tuple[bytes, float]],
    destination: Path,
    *,
    width: int,
    colors: int,
    stride: int,
) -> int:
    images, durations = load_frames(drop_frames(frames, stride), width)
    palette = shared_palette(images, colors)
    paletted = [
        image.quantize(palette=palette, dither=Image.Dither.NONE) for image in images
    ]
    destination.parent.mkdir(parents=True, exist_ok=True)
    paletted[0].save(
        destination,
        save_all=True,
        append_images=paletted[1:],
        duration=durations,
        loop=0,
        optimize=True,
        # 1 = leave the frame in place, which lets Pillow store only the changed
        # bounding box per frame; disposal=2 would write a full frame every time.
        disposal=1,
    )
    return destination.stat().st_size


def assemble(frames: list[tuple[bytes, float]], destination: Path, width: int, colors: int):
    """Fit the GIF under MAX_GIF_BYTES, reporting every knob that had to move."""
    attempts = [
        (width, colors, 1),
        (width, max(64, colors // 2), 1),
        (min(width, 900), 64, 1),
        (min(width, 800), 48, 1),
        (min(width, 800), 48, 2),
        (min(width, 700), 32, 2),
        (640, 32, 3),
    ]
    requested = attempts[0]
    for candidate in attempts:
        size = write_gif(
            frames,
            destination,
            width=candidate[0],
            colors=candidate[1],
            stride=candidate[2],
        )
        if size <= MAX_GIF_BYTES:
            return size, requested, candidate
        print(
            f"  {size / 1_000_000:.2f} MB at {candidate[0]}px, {candidate[1]} colors, "
            f"every {candidate[2]} frame(s); retrying smaller"
        )
    return destination.stat().st_size, requested, attempts[-1]


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #


def main() -> int:
    parser = argparse.ArgumentParser(description="Record the Beacon demo GIF and stills.")
    parser.add_argument(
        "--url",
        default="http://localhost:8080",
        help="app URL (default: http://localhost:8080)",
    )
    parser.add_argument(
        "--output",
        default=str(ROOT / "docs" / "demo.gif"),
        help="GIF path (default: docs/demo.gif)",
    )
    parser.add_argument(
        "--stills",
        default=str(ROOT / "docs" / "images"),
        help="directory for the three stills (default: docs/images)",
    )
    parser.add_argument("--width", type=int, default=1000, help="GIF width in px")
    parser.add_argument("--colors", type=int, default=128, help="GIF palette size")
    parser.add_argument("--fps", type=float, default=10.0, help="motion capture rate")
    parser.add_argument(
        "--health-timeout",
        type=float,
        default=120.0,
        help="seconds to wait for a sleeping free-tier service",
    )
    parser.add_argument(
        "--channel",
        default="",
        help="browser channel to use instead of the bundled Chromium (chrome, msedge)",
    )
    args = parser.parse_args()

    base_url = args.url.rstrip("/")
    api_url = f"{base_url}/api/v1"
    output = Path(args.output)
    stills_dir = Path(args.stills)

    print(f"Waiting for {base_url}/health ...")
    health = wait_for_health(base_url, args.health_timeout)
    print(f"  up: ai_mode={health.get('ai_mode')} provider={health.get('llm_provider')}")

    target = find_target_incident(api_url)
    print(f"  target incident: {target['title']} ({target['id']})")
    for item in remove_leftovers(api_url, target):
        print(f"  cleaned up leftover {item}")

    # A ready summary makes the on-camera action "Regenerate", as the walkthrough
    # describes; the row is deleted with the rest of the created data at the end.
    state: dict = {"target_id": target["id"], "insights": [], "note_id": None, "incident_id": None}
    summary = api(
        f"{api_url}/incidents/{target['id']}/insights", method="POST", payload={"kind": "summary"}
    )
    state["insights"].append(summary["id"])

    stills: list[Path] = []
    try:
        with sync_playwright() as playwright:
            channels = [args.channel] if args.channel else ["", "msedge", "chrome"]
            browser = None
            last_error: Exception | None = None
            for channel in channels:
                try:
                    browser = playwright.chromium.launch(
                        headless=True, channel=channel or None
                    )
                    print(f"  browser: {channel or 'bundled chromium'}")
                    break
                except Exception as exc:  # noqa: BLE001 - try the next channel
                    last_error = exc
            if browser is None:
                raise SystemExit(f"Could not launch a browser: {last_error}")

            context = browser.new_context(
                viewport=VIEWPORT,
                device_scale_factor=1,
                color_scheme="dark",
            )
            page = context.new_page()
            page.set_default_timeout(30_000)
            rec = Recorder(page, args.fps)
            record(page, rec, base_url, stills_dir, state, target["title"])
            stills = sorted(stills_dir.glob("*.png"))
            context.close()
            browser.close()
    finally:
        for item in delete_created(api_url, state):
            print(f"  removed recording data: {item}")

    size, requested, chosen = assemble(rec.frames, output, args.width, args.colors)
    duration = rec.duration
    print()
    print(f"GIF: {output} ({size / 1_000_000:.2f} MB, {len(rec.frames)} frames, {duration:.1f}s)")
    if chosen != requested:
        print("  changed to fit 4 MB:")
        if chosen[0] != requested[0]:
            print(f"    width {requested[0]} -> {chosen[0]} px")
        if chosen[1] != requested[1]:
            print(f"    colors {requested[1]} -> {chosen[1]}")
        if chosen[2] != requested[2]:
            print(f"    every {chosen[2]}nd frame kept")
    for still in stills:
        print(f"Still: {still} ({still.stat().st_size / 1000:.0f} kB)")
    if not 20 <= duration <= 32:
        print(f"Warning: {duration:.1f}s is outside the 25-30s target.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
