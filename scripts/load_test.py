#!/usr/bin/env python3
"""Generate realistic traffic against a local Beacon stack and report latency.

Closed-loop virtual users: each one picks an action by weight, waits for the
answer, thinks briefly, and repeats until the time is up. The mix leans on
reads the way a responder's day does, with writes and AI insight generation
(the offline mock) mixed in:

    list (first page)       25%     detail with notes    20%
    list with a filter      15%     stats                10%
    search (q=)             10%     add a note            8%
    generate an insight      5%     patch an incident     4%
                                    report an incident    3%

    python scripts/load_test.py --duration 60 --users 10
    python scripts/load_test.py --base-url http://127.0.0.1:8080 --json run.json

Every request carries X-Request-ID ``load-<user>-<n>`` so it can be found in
the API logs, and each virtual user sends its own X-Forwarded-For address so
the rate limiter (if on) budgets users separately when the API trusts that
header. Only loopback targets are allowed unless --allow-remote is given:
this is not for the public demo. Needs httpx (in the backend's environment).
"""

from __future__ import annotations

import argparse
import asyncio
import ipaddress
import json
import math
import random
import statistics
import sys
import time
from collections import defaultdict
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

import httpx

API = "/api/v1"
SEARCH_TERMS = ["queue", "timeout", "workflow", "webhook", "latency", "certificate", "export"]
# Services from the seed data (backend/app/seed.py).
SERVICES = ["workflow-engine", "core-api", "reporting-api", "integration-gateway", "auth-service", "scheduler"]
SEVERITIES = ["sev1", "sev2", "sev3", "sev4"]
STATUSES = ["open", "in_progress", "mitigated", "resolved", "closed"]


@dataclass
class Sample:
    action: str
    status: int
    seconds: float


@dataclass
class Results:
    samples: list[Sample] = field(default_factory=list)
    transport_errors: dict[str, int] = field(default_factory=lambda: defaultdict(int))


@dataclass
class User:
    index: int
    client: httpx.AsyncClient
    rng: random.Random
    incident_ids: list[str]
    results: Results
    sent: int = 0

    async def call(self, action: str, method: str, url: str, **kwargs: Any) -> httpx.Response | None:
        self.sent += 1
        headers = {"X-Request-ID": f"load-{self.index}-{self.sent}"}
        started = time.perf_counter()
        try:
            response = await self.client.request(method, url, headers=headers, **kwargs)
        except httpx.HTTPError as exc:
            self.results.transport_errors[type(exc).__name__] += 1
            return None
        self.results.samples.append(Sample(action, response.status_code, time.perf_counter() - started))
        return response

    def some_incident(self) -> str | None:
        return self.rng.choice(self.incident_ids) if self.incident_ids else None


# --------------------------------------------------------------------------- actions


async def list_first_page(user: User) -> None:
    await user.call("list", "GET", f"{API}/incidents", params={"limit": 25})


async def list_filtered(user: User) -> None:
    params: dict[str, Any] = {"limit": 25, "offset": user.rng.choice([0, 0, 25, 50])}
    choice = user.rng.random()
    if choice < 0.4:
        params["status"] = user.rng.choice(STATUSES)
    elif choice < 0.8:
        params["severity"] = user.rng.choice(SEVERITIES)
    else:
        params["service"] = user.rng.choice(SERVICES)
    await user.call("list_filtered", "GET", f"{API}/incidents", params=params)


async def search(user: User) -> None:
    params = {"q": user.rng.choice(SEARCH_TERMS), "limit": 25}
    await user.call("search", "GET", f"{API}/incidents", params=params)


async def stats(user: User) -> None:
    await user.call("stats", "GET", f"{API}/incidents/stats")


async def detail(user: User) -> None:
    incident_id = user.some_incident()
    if incident_id:
        await user.call("detail", "GET", f"{API}/incidents/{incident_id}", params={"include": "notes"})


async def add_note(user: User) -> None:
    incident_id = user.some_incident()
    if incident_id:
        body = {
            "body": f"Load test update {user.sent}: checked dashboards, no change yet.",
            "author": f"load.user{user.index}",
            "note_type": user.rng.choice(["update", "comment"]),
        }
        await user.call("add_note", "POST", f"{API}/incidents/{incident_id}/notes", json=body)


async def patch_incident(user: User) -> None:
    incident_id = user.some_incident()
    if incident_id:
        patch = {"severity": user.rng.choice(SEVERITIES)}
        await user.call("patch", "PATCH", f"{API}/incidents/{incident_id}", json=patch)


async def report_incident(user: User) -> None:
    body = {
        "title": f"Load test incident {user.index}-{user.sent}",
        "description": "Synthetic incident created by scripts/load_test.py.",
        "service": user.rng.choice(SERVICES),
        "severity": user.rng.choice(SEVERITIES),
        "reporter": f"load.user{user.index}",
    }
    response = await user.call("create", "POST", f"{API}/incidents", json=body)
    if response is not None and response.status_code == 201:
        user.incident_ids.append(response.json()["id"])


async def generate_insight(user: User) -> None:
    incident_id = user.some_incident()
    if incident_id:
        kind = user.rng.choice(["summary", "root_cause"])
        await user.call(
            f"insight_{kind}", "POST", f"{API}/incidents/{incident_id}/insights", json={"kind": kind}
        )


ACTIONS: list[tuple[Callable[[User], Awaitable[None]], int]] = [
    (list_first_page, 25),
    (list_filtered, 15),
    (search, 10),
    (stats, 10),
    (detail, 20),
    (add_note, 8),
    (generate_insight, 5),
    (patch_incident, 4),
    (report_incident, 3),
]


# --------------------------------------------------------------------------- running


async def load_incident_ids(client: httpx.AsyncClient, pages: int = 4) -> list[str]:
    ids: list[str] = []
    for page in range(pages):
        response = await client.get(f"{API}/incidents", params={"limit": 100, "offset": page * 100})
        response.raise_for_status()
        items = response.json()["items"]
        ids.extend(item["id"] for item in items)
        if len(items) < 100:
            break
    return ids


async def virtual_user(
    index: int, base_url: str, deadline: float, ids: list[str], results: Results, seed: int, think: float
) -> None:
    rng = random.Random(seed + index)
    address = f"198.18.{index // 250}.{index % 250 + 1}"  # benchmark range, one per user
    async with httpx.AsyncClient(
        base_url=base_url, timeout=30, headers={"X-Forwarded-For": address}
    ) as client:
        user = User(index, client, rng, list(ids), results)
        functions = [fn for fn, _ in ACTIONS]
        weights = [weight for _, weight in ACTIONS]
        while time.monotonic() < deadline:
            await rng.choices(functions, weights)[0](user)
            if think:
                await asyncio.sleep(rng.uniform(0, think))


async def run(args: argparse.Namespace) -> Results:
    async with httpx.AsyncClient(base_url=args.base_url, timeout=30) as client:
        health = await client.get("/health")
        health.raise_for_status()
        ids = await load_incident_ids(client)
    if not ids:
        raise SystemExit("no incidents found: seed the database first (python -m app.seed)")
    print(
        f"{args.users} users for {args.duration}s against {args.base_url} "
        f"({len(ids)} incident IDs loaded)",
        file=sys.stderr,
    )
    results = Results()
    deadline = time.monotonic() + args.duration
    await asyncio.gather(
        *(
            virtual_user(i, args.base_url, deadline, ids, results, args.seed, args.think)
            for i in range(args.users)
        )
    )
    return results


# --------------------------------------------------------------------------- report


def percentile(values: Sequence[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(1, math.ceil(pct / 100 * len(ordered))) - 1]


def summarise(results: Results, duration: float) -> dict[str, Any]:
    by_action: dict[str, list[Sample]] = defaultdict(list)
    for sample in results.samples:
        by_action[sample.action].append(sample)

    def row(name: str, samples: list[Sample]) -> dict[str, Any]:
        ms = [s.seconds * 1000 for s in samples]
        return {
            "action": name,
            "requests": len(samples),
            "rps": len(samples) / duration if duration else None,
            "errors_5xx": sum(1 for s in samples if s.status >= 500),
            "rate_limited": sum(1 for s in samples if s.status == 429),
            "other_4xx": sum(1 for s in samples if 400 <= s.status < 500 and s.status != 429),
            "mean_ms": statistics.fmean(ms) if ms else None,
            "p50_ms": percentile(ms, 50),
            "p95_ms": percentile(ms, 95),
            "p99_ms": percentile(ms, 99),
            "max_ms": max(ms) if ms else None,
        }

    rows = [row(name, samples) for name, samples in sorted(by_action.items())]
    return {
        "total": row("ALL", results.samples),
        "actions": rows,
        "transport_errors": dict(results.transport_errors),
    }


def render(summary: dict[str, Any]) -> str:
    columns = [
        ("action", "action"), ("requests", "requests"), ("rps", "req/s"),
        ("errors_5xx", "5xx"), ("rate_limited", "429"), ("other_4xx", "4xx"),
        ("p50_ms", "p50 ms"), ("p95_ms", "p95 ms"), ("p99_ms", "p99 ms"), ("max_ms", "max ms"),
    ]

    def fmt(value: Any) -> str:
        if value is None or (isinstance(value, float) and math.isnan(value)):
            return "-"
        return f"{value:.1f}" if isinstance(value, float) else str(value)

    rows = [*summary["actions"], summary["total"]]
    cells = [[fmt(r[key]) for key, _ in columns] for r in rows]
    headers = [title for _, title in columns]
    widths = [max(len(c) for c in col) for col in zip(headers, *cells, strict=True)]
    line = lambda values: "  ".join(  # noqa: E731
        v.ljust(w) if i == 0 else v.rjust(w) for i, (v, w) in enumerate(zip(values, widths, strict=True))
    )
    out = [line(headers), "  ".join("-" * w for w in widths)]
    out += [line(c) for c in cells[:-1]] + ["  ".join("-" * w for w in widths), line(cells[-1])]
    if summary["transport_errors"]:
        out.append(f"transport errors: {summary['transport_errors']}")
    return "\n".join(out)


def _is_loopback(url: str) -> bool:
    host = urlparse(url).hostname or ""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--base-url", default="http://127.0.0.1:8010", help="API (default compose port)")
    parser.add_argument("--duration", type=float, default=60, help="seconds (default 60)")
    parser.add_argument("--users", type=int, default=10, help="concurrent virtual users (default 10)")
    parser.add_argument("--think", type=float, default=0.1, help="max think time per user, seconds")
    parser.add_argument("--seed", type=int, default=7, help="random seed for the action mix")
    parser.add_argument("--json", dest="json_path", default=None, help="also write the summary here")
    parser.add_argument("--allow-remote", action="store_true", help="allow a non-loopback target")
    args = parser.parse_args(argv)

    if not _is_loopback(args.base_url) and not args.allow_remote:
        parser.error(f"refusing to load-test {args.base_url}: pass --allow-remote if you mean it")

    started = time.monotonic()
    results = asyncio.run(run(args))
    elapsed = time.monotonic() - started
    summary = summarise(results, elapsed)
    summary["config"] = {
        "base_url": args.base_url, "users": args.users, "duration_s": args.duration,
        "think_s": args.think, "seed": args.seed, "elapsed_s": round(elapsed, 1),
    }
    print(render(summary))
    if args.json_path:
        with open(args.json_path, "w", encoding="utf-8") as handle:
            json.dump(summary, handle, indent=2, default=lambda v: None)
    return 1 if summary["total"]["errors_5xx"] or summary["transport_errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
