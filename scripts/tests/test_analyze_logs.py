"""Unit tests for scripts/analyze_logs.py against tests/fixtures/sample.log."""

from __future__ import annotations

import io
import json
import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import analyze_logs as al  # noqa: E402

FIXTURE = Path(__file__).parent / "fixtures" / "sample.log"


@pytest.fixture(scope="module")
def report() -> dict:
    with FIXTURE.open(encoding="utf-8") as handle:
        return al.build_report(al.parse(handle), slowest=3, window_seconds=60)


def test_prefixed_and_bare_lines_are_parsed_and_junk_is_counted(report: dict) -> None:
    overview = report["overview"]
    assert overview["lines"] == 26
    # Two non-JSON lines, one broken JSON line, one http_request missing status_code.
    assert overview["skipped_lines"] == 4
    assert overview["requests"] == 18


def test_error_rates(report: dict) -> None:
    assert report["overview"]["error_rate_5xx"] == pytest.approx(3 / 18)
    assert report["overview"]["client_error_rate_4xx"] == pytest.approx(1 / 18)
    assert report["status_codes"] == {200: 13, 201: 1, 404: 1, 500: 3}


def test_paths_are_grouped_into_templates(report: dict) -> None:
    routes = {(r["method"], r["route"]): r for r in report["routes"]}
    assert set(routes) == {
        ("GET", "/api/v1/incidents"),
        ("GET", "/api/v1/incidents/{id}"),
        ("GET", "/api/v1/incidents/{id}/notes"),
        ("POST", "/api/v1/incidents"),
    }
    notes = routes[("GET", "/api/v1/incidents/{id}/notes")]
    assert (notes["count"], notes["errors_5xx"]) == (5, 3)
    assert (notes["p50"], notes["p95"], notes["max"]) == (800.0, 1200.0, 1200.0)


def test_slowest_requests_carry_their_request_ids(report: dict) -> None:
    assert [(r["request_id"], r["latency_ms"]) for r in report["slowest"]] == [
        ("req-015", 1200.0),
        ("req-014", 950.0),
        ("req-016", 800.0),
    ]


def test_llm_statistics(report: dict) -> None:
    rows = {r["kind"]: r for r in report["llm"]}
    summary = rows["summary"]
    assert (summary["calls"], summary["failures"], summary["retried_calls"]) == (2, 0, 1)
    assert summary["attempts"] == 3
    assert (summary["input_tokens"], summary["output_tokens"]) == (610, 165)
    assert summary["tokens_estimated"] is True
    root = rows["root_cause"]
    assert (root["calls"], root["failures"], root["input_tokens"]) == (1, 1, 0)


def test_the_slow_failing_window_is_the_only_anomaly(report: dict) -> None:
    [anomaly] = report["anomalies"]
    assert anomaly["window_start"] == "2026-12-01T10:02:00+00:00"
    assert anomaly["errors_5xx"] == 3
    assert len(anomaly["reasons"]) == 2  # latency and errors
    assert anomaly["slowest_request_id"] == "req-015"


def test_quiet_windows_are_not_anomalies() -> None:
    requests = [
        al.Request(None, f"r{i}", "GET", "/x", "/x", 200, 10.0) for i in range(20)
    ]
    assert al.find_anomalies(requests, window_seconds=60) == []


@pytest.mark.parametrize(
    ("pct", "expected"), [(50, 3.0), (95, 5.0), (99, 5.0), (0, 1.0), (100, 5.0)]
)
def test_nearest_rank_percentile(pct: float, expected: float) -> None:
    assert al.percentile([5.0, 1.0, 4.0, 2.0, 3.0], pct) == expected


def test_percentile_of_nothing_is_nan() -> None:
    assert math.isnan(al.percentile([], 50))


@pytest.mark.parametrize(
    ("path", "template"),
    [
        ("/api/v1/incidents/6f1c2a9e-1b2c-4d3e-8f90-0a1b2c3d4e5f/notes?limit=5", "/api/v1/incidents/{id}/notes"),
        ("/api/v1/incidents/42", "/api/v1/incidents/{id}"),
        ("/health", "/health"),
    ],
)
def test_route_template(path: str, template: str) -> None:
    assert al.route_template(path) == template


def test_json_output_is_valid_and_has_no_nan(capsys) -> None:
    assert al.main([str(FIXTURE), "--json"]) == 0
    out = capsys.readouterr().out
    assert "NaN" not in out
    assert json.loads(out)["overview"]["requests"] == 18


def test_text_output_reads_stdin(capsys) -> None:
    stdin = io.StringIO(FIXTURE.read_text(encoding="utf-8"))
    assert al.main([], stdin=stdin) == 0
    out = capsys.readouterr().out
    for heading in ("== Overview", "== Routes", "== Slowest", "== LLM calls", "== Anomalies"):
        assert heading in out


def test_empty_input_does_not_crash(capsys) -> None:
    assert al.main([], stdin=io.StringIO("")) == 0
    assert "(none)" in capsys.readouterr().out
