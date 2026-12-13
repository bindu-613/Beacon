#!/usr/bin/env python3
"""Summarise Beacon's JSON logs: traffic, latency, errors, LLM calls, anomalies.

Reads the API's one-JSON-object-per-line logs from files or stdin. Lines with
a prefix before the JSON (``docker compose logs`` adds ``api-1  | ``) are
handled; lines that are not JSON are counted and skipped.

    docker compose logs --no-color api | python scripts/analyze_logs.py
    python scripts/analyze_logs.py api.log --slowest 20 --window 30
    python scripts/analyze_logs.py api.log --json > report.json

Paths are grouped into route templates by replacing UUIDs and numbers with
{id}, because the request log records the raw path. Percentiles use the
nearest-rank method on the recorded latency_ms values. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, TextIO

_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_NUMBER = re.compile(r"/\d+(?=/|$)")


# --------------------------------------------------------------------------- parsing


@dataclass
class Request:
    timestamp: datetime | None
    request_id: str | None
    method: str
    path: str
    route: str
    status: int
    latency_ms: float


@dataclass
class LLMCall:
    timestamp: datetime | None
    provider: str
    kind: str
    success: bool
    attempts: int
    latency_ms: float
    input_tokens: int | None
    output_tokens: int | None
    tokens_estimated: bool
    request_id: str | None


@dataclass
class Parsed:
    requests: list[Request] = field(default_factory=list)
    llm_calls: list[LLMCall] = field(default_factory=list)
    events: Counter[str] = field(default_factory=Counter)
    lines: int = 0
    skipped: int = 0


def route_template(path: str) -> str:
    """``/api/v1/incidents/<uuid>/notes`` -> ``/api/v1/incidents/{id}/notes``."""
    path = path.split("?", 1)[0]
    return _NUMBER.sub("/{id}", _UUID.sub("{id}", path))


def _timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def parse_line(line: str) -> dict[str, Any] | None:
    start = line.find("{")
    if start < 0:
        return None
    try:
        record = json.loads(line[start:])
    except json.JSONDecodeError:
        return None
    return record if isinstance(record, dict) else None


def parse(lines: Iterable[str]) -> Parsed:
    parsed = Parsed()
    for line in lines:
        if not line.strip():
            continue
        parsed.lines += 1
        record = parse_line(line)
        if record is None:
            parsed.skipped += 1
            continue
        event = str(record.get("event", "")) or "<no event>"
        parsed.events[event] += 1
        try:
            if event == "http_request":
                path = str(record["path"])
                parsed.requests.append(
                    Request(
                        timestamp=_timestamp(record.get("timestamp")),
                        request_id=record.get("request_id"),
                        method=str(record.get("method", "?")),
                        path=path,
                        route=route_template(path),
                        status=int(record["status_code"]),
                        latency_ms=float(record["latency_ms"]),
                    )
                )
            elif event == "llm_call":
                parsed.llm_calls.append(
                    LLMCall(
                        timestamp=_timestamp(record.get("timestamp")),
                        provider=str(record.get("provider", "?")),
                        kind=str(record.get("insight_kind", "?")),
                        success=bool(record.get("success")),
                        attempts=int(record.get("attempts", 1)),
                        latency_ms=float(record.get("latency_ms", 0.0)),
                        input_tokens=record.get("input_tokens"),
                        output_tokens=record.get("output_tokens"),
                        tokens_estimated=bool(
                            record.get("tokens_estimated", record.get("provider") == "mock")
                        ),
                        request_id=record.get("request_id"),
                    )
                )
        except (KeyError, TypeError, ValueError):
            parsed.skipped += 1
    return parsed


# --------------------------------------------------------------------------- statistics


def percentile(values: Sequence[float], pct: float) -> float:
    """Nearest-rank percentile: the smallest value with at least pct% at or below it."""
    if not values:
        return float("nan")
    ordered = sorted(values)
    rank = max(1, math.ceil(pct / 100 * len(ordered)))
    return ordered[rank - 1]


def latency_summary(values: Sequence[float]) -> dict[str, float]:
    return {
        "p50": percentile(values, 50),
        "p95": percentile(values, 95),
        "p99": percentile(values, 99),
        "max": max(values) if values else float("nan"),
    }


def route_stats(requests: Sequence[Request]) -> list[dict[str, Any]]:
    groups: dict[tuple[str, str], list[Request]] = defaultdict(list)
    for request in requests:
        groups[(request.method, request.route)].append(request)
    rows = []
    for (method, route), items in groups.items():
        latencies = [r.latency_ms for r in items]
        rows.append(
            {
                "method": method,
                "route": route,
                "count": len(items),
                "errors_5xx": sum(1 for r in items if r.status >= 500),
                "client_errors_4xx": sum(1 for r in items if 400 <= r.status < 500),
                **latency_summary(latencies),
            }
        )
    rows.sort(key=lambda row: (-row["count"], row["route"]))
    return rows


def llm_stats(calls: Sequence[LLMCall]) -> list[dict[str, Any]]:
    groups: dict[tuple[str, str], list[LLMCall]] = defaultdict(list)
    for call in calls:
        groups[(call.provider, call.kind)].append(call)
    rows = []
    for (provider, kind), items in sorted(groups.items()):
        latencies = [c.latency_ms for c in items]
        rows.append(
            {
                "provider": provider,
                "kind": kind,
                "calls": len(items),
                "failures": sum(1 for c in items if not c.success),
                "retried_calls": sum(1 for c in items if c.attempts > 1),
                "attempts": sum(c.attempts for c in items),
                "p50": percentile(latencies, 50),
                "p95": percentile(latencies, 95),
                "input_tokens": sum(c.input_tokens or 0 for c in items),
                "output_tokens": sum(c.output_tokens or 0 for c in items),
                "tokens_estimated": any(c.tokens_estimated for c in items),
            }
        )
    return rows


def find_anomalies(
    requests: Sequence[Request],
    *,
    window_seconds: int,
    min_requests: int = 5,
    latency_factor: float = 3.0,
    error_rate_threshold: float = 0.1,
    min_errors: int = 3,
) -> list[dict[str, Any]]:
    """Time windows whose p95 latency or 5xx rate stands out from the rest.

    A latency spike is a window whose p95 is more than ``latency_factor`` times
    the median of all windows' p95. An error spike is a window with at least
    ``min_errors`` 5xx responses and a 5xx rate above ``error_rate_threshold``.
    Windows with fewer than ``min_requests`` requests are ignored.
    """
    timed = [r for r in requests if r.timestamp is not None]
    if not timed:
        return []
    origin = min(r.timestamp for r in timed if r.timestamp)
    windows: dict[int, list[Request]] = defaultdict(list)
    for request in timed:
        assert request.timestamp is not None
        offset = (request.timestamp - origin).total_seconds()
        windows[int(offset // window_seconds)].append(request)

    eligible = {index: items for index, items in windows.items() if len(items) >= min_requests}
    if not eligible:
        return []
    p95s = {index: percentile([r.latency_ms for r in items], 95) for index, items in eligible.items()}
    baseline = percentile(sorted(p95s.values()), 50)

    anomalies = []
    for index in sorted(eligible):
        items = eligible[index]
        start = min(r.timestamp for r in items if r.timestamp)
        errors = sum(1 for r in items if r.status >= 500)
        error_rate = errors / len(items)
        reasons = []
        if baseline > 0 and p95s[index] > latency_factor * baseline:
            reasons.append(
                f"p95 {p95s[index]:.0f} ms is {p95s[index] / baseline:.1f}x the typical "
                f"{baseline:.0f} ms"
            )
        if errors >= min_errors and error_rate > error_rate_threshold:
            reasons.append(f"{errors} of {len(items)} requests failed with 5xx ({error_rate:.0%})")
        if reasons:
            slowest = max(items, key=lambda r: r.latency_ms)
            anomalies.append(
                {
                    "window_start": start.isoformat() if start else None,
                    "window_seconds": window_seconds,
                    "requests": len(items),
                    "p95_ms": p95s[index],
                    "errors_5xx": errors,
                    "reasons": reasons,
                    "slowest_request_id": slowest.request_id,
                }
            )
    return anomalies


def build_report(
    parsed: Parsed, *, slowest: int = 10, window_seconds: int = 60
) -> dict[str, Any]:
    requests = parsed.requests
    timestamps = [r.timestamp for r in requests if r.timestamp]
    total = len(requests)
    errors = sum(1 for r in requests if r.status >= 500)
    duration = (max(timestamps) - min(timestamps)).total_seconds() if len(timestamps) > 1 else 0
    return {
        "overview": {
            "lines": parsed.lines,
            "skipped_lines": parsed.skipped,
            "requests": total,
            "first": min(timestamps).isoformat() if timestamps else None,
            "last": max(timestamps).isoformat() if timestamps else None,
            "duration_seconds": duration,
            "requests_per_second": total / duration if duration else None,
            "error_rate_5xx": errors / total if total else 0.0,
            "client_error_rate_4xx": (
                sum(1 for r in requests if 400 <= r.status < 500) / total if total else 0.0
            ),
            **{f"overall_{k}": v for k, v in latency_summary([r.latency_ms for r in requests]).items()},
        },
        "events": dict(parsed.events.most_common()),
        "status_codes": dict(sorted(Counter(r.status for r in requests).items())),
        "routes": route_stats(requests),
        "slowest": [
            {
                "request_id": r.request_id,
                "method": r.method,
                "route": r.route,
                "status": r.status,
                "latency_ms": r.latency_ms,
                "timestamp": r.timestamp.isoformat() if r.timestamp else None,
            }
            for r in sorted(requests, key=lambda r: r.latency_ms, reverse=True)[:slowest]
        ],
        "llm": llm_stats(parsed.llm_calls),
        "anomalies": find_anomalies(requests, window_seconds=window_seconds),
    }


# --------------------------------------------------------------------------- output


def _fmt(value: Any) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        if math.isnan(value):
            return "-"
        return f"{value:.1f}"
    return "-" if value is None else str(value)


def table(rows: Sequence[dict[str, Any]], columns: Sequence[tuple[str, str]]) -> str:
    if not rows:
        return "  (none)"
    header = [title for _, title in columns]
    body = [[_fmt(row.get(key)) for key, _ in columns] for row in rows]
    widths = [max(len(cell) for cell in col) for col in zip(header, *body, strict=True)]

    def line(cells: Sequence[str]) -> str:
        return "  " + "  ".join(
            cell.ljust(width) if index < 2 else cell.rjust(width)
            for index, (cell, width) in enumerate(zip(cells, widths, strict=True))
        )

    out = [line(header), "  " + "  ".join("-" * w for w in widths)]
    out.extend(line(cells) for cells in body)
    return "\n".join(out)


def render_text(report: dict[str, Any]) -> str:
    o = report["overview"]
    rps = o["requests_per_second"]
    parts = [
        "== Overview",
        f"  lines {o['lines']} (skipped {o['skipped_lines']}) · requests {o['requests']}"
        f" · {o['first'] or '-'} → {o['last'] or '-'}"
        + (f" · {rps:.1f} req/s" if rps else ""),
        (f"  5xx rate {o['error_rate_5xx']:.2%} · 4xx rate {o['client_error_rate_4xx']:.2%}"
        f" · latency p50 {_fmt(o['overall_p50'])} ms, p95 {_fmt(o['overall_p95'])} ms,"
        f" p99 {_fmt(o['overall_p99'])} ms, max {_fmt(o['overall_max'])} ms"),
        "",
        "== Routes (latency in ms)",
        table(
            report["routes"],
            [
                ("method", "method"),
                ("route", "route"),
                ("count", "count"),
                ("errors_5xx", "5xx"),
                ("client_errors_4xx", "4xx"),
                ("p50", "p50"),
                ("p95", "p95"),
                ("p99", "p99"),
                ("max", "max"),
            ],
        ),
        "",
        "== Status codes",
        table(
            [{"status": k, "count": v} for k, v in report["status_codes"].items()],
            [("status", "status"), ("count", "count")],
        ),
        "",
        f"== Slowest {len(report['slowest'])} requests",
        table(
            report["slowest"],
            [
                ("request_id", "request_id"),
                ("route", "route"),
                ("method", "method"),
                ("status", "status"),
                ("latency_ms", "ms"),
            ],
        ),
        "",
        "== LLM calls (latency in ms)",
        table(
            report["llm"],
            [
                ("provider", "provider"),
                ("kind", "kind"),
                ("calls", "calls"),
                ("failures", "failed"),
                ("retried_calls", "retried"),
                ("attempts", "attempts"),
                ("p50", "p50"),
                ("p95", "p95"),
                ("input_tokens", "tokens in"),
                ("output_tokens", "tokens out"),
                ("tokens_estimated", "estimated"),
            ],
        ),
        "",
        "== Anomalies",
    ]
    if report["anomalies"]:
        for anomaly in report["anomalies"]:
            parts.append(
                f"  {anomaly['window_start']} ({anomaly['window_seconds']}s, "
                f"{anomaly['requests']} requests): " + "; ".join(anomaly["reasons"])
                + f" · slowest request {anomaly['slowest_request_id']}"
            )
    else:
        parts.append("  (none)")
    return "\n".join(parts) + "\n"


def _json_safe(value: Any) -> Any:
    if isinstance(value, float) and math.isnan(value):
        return None
    if isinstance(value, dict):
        return {k: _json_safe(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_json_safe(v) for v in value]
    return value


def _read(paths: Sequence[Path], stdin: TextIO) -> Iterable[str]:
    if not paths:
        yield from stdin
        return
    for path in paths:
        with path.open(encoding="utf-8", errors="replace") as handle:
            yield from handle


def main(argv: Sequence[str] | None = None, stdin: TextIO = sys.stdin) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("files", nargs="*", type=Path, help="log files (default: stdin)")
    parser.add_argument("--slowest", type=int, default=10, help="how many slow requests to list")
    parser.add_argument("--window", type=int, default=60, help="anomaly window in seconds")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    args = parser.parse_args(argv)

    report = build_report(
        parse(_read(args.files, stdin)), slowest=args.slowest, window_seconds=args.window
    )
    if args.json:
        print(json.dumps(_json_safe(report), indent=2))
    else:
        sys.stdout.write(render_text(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
