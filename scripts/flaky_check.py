#!/usr/bin/env python3
"""Run a test command N times and report tests whose outcome is not stable.

Every run writes a JUnit XML report; the per-test outcomes are then compared
across runs. A test that both passed and failed is flaky. Standard library
only, so it runs from any of the project's Python environments.

    python scripts/flaky_check.py --runs 5 -- pytest tests -p no:cacheprovider
    python scripts/flaky_check.py --runs 5 --cwd e2e -- npx playwright test

Where the report goes:

* ``{junit}`` anywhere in the command is replaced by the report path;
* otherwise a pytest command gets ``--junitxml=<path>`` appended;
* the path is also exported as FLAKY_JUNIT_PATH and PLAYWRIGHT_JUNIT_OUTPUT_NAME
  (the Playwright config adds its junit reporter when that variable is set).

Exit codes: 0 no flaky tests, 1 flaky tests found (with --fail-on-flaky, the
default), 2 a run produced no report.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path

PASS, FAIL, SKIP = "passed", "failed", "skipped"


@dataclass
class TestHistory:
    name: str
    outcomes: list[str] = field(default_factory=list)

    @property
    def passed(self) -> int:
        return self.outcomes.count(PASS)

    @property
    def failed(self) -> int:
        return self.outcomes.count(FAIL)

    @property
    def skipped(self) -> int:
        return self.outcomes.count(SKIP)

    def verdict(self, runs: int) -> str:
        missing = runs - len(self.outcomes)
        if self.passed and self.failed:
            return "FLAKY"
        if self.failed:
            return "always fails" if not missing else "fails (missing in some runs)"
        if missing:
            return "missing in some runs"
        if self.skipped == len(self.outcomes):
            return "skipped"
        return "stable"


def parse_junit(path: Path) -> dict[str, str]:
    """Map ``classname::name`` to passed/failed/skipped for one report."""
    root = ET.parse(path).getroot()
    results: dict[str, str] = {}
    for case in root.iter("testcase"):
        name = f"{case.get('classname', '')}::{case.get('name', '')}".strip(":")
        if case.find("failure") is not None or case.find("error") is not None:
            outcome = FAIL
        elif case.find("skipped") is not None:
            outcome = SKIP
        else:
            outcome = PASS
        # A name repeated inside one report (retries) counts as failed if any attempt failed.
        if results.get(name) == FAIL:
            continue
        results[name] = outcome
    return results


def merge(reports: Iterable[dict[str, str]]) -> dict[str, TestHistory]:
    histories: dict[str, TestHistory] = {}
    for report in reports:
        for name, outcome in report.items():
            histories.setdefault(name, TestHistory(name)).outcomes.append(outcome)
    return histories


def build_command(command: Sequence[str], junit_path: Path) -> list[str]:
    token = "{junit}"
    if any(token in part for part in command):
        return [part.replace(token, str(junit_path)) for part in command]
    if any(Path(part).stem == "pytest" or part == "pytest" for part in command):
        return [*command, f"--junitxml={junit_path}"]
    return list(command)


def render_table(histories: dict[str, TestHistory], runs: int, *, show_stable: bool) -> str:
    rows = [
        (h.verdict(runs), h.name, h.passed, h.failed, h.skipped)
        for h in histories.values()
        if show_stable or h.verdict(runs) not in {"stable", "skipped"}
    ]
    order = {"FLAKY": 0}
    rows.sort(key=lambda row: (order.get(row[0], 1), row[1]))
    if not rows:
        return "(no unstable tests)"

    headers = ("verdict", "test", "pass", "fail", "skip")
    widths = [max(len(str(value)) for value in column) for column in zip(headers, *rows, strict=True)]
    widths[1] = min(widths[1], 90)

    def fmt(values: Sequence[object]) -> str:
        cells = []
        for index, value in enumerate(values):
            text = str(value)
            if len(text) > widths[index]:
                text = "…" + text[-(widths[index] - 1) :]
            cells.append(text.rjust(widths[index]) if index >= 2 else text.ljust(widths[index]))
        return "  ".join(cells)

    lines = [fmt(headers), "  ".join("-" * width for width in widths)]
    lines.extend(fmt(row) for row in rows)
    return "\n".join(lines)


class NoReportError(RuntimeError):
    """A run finished without writing its JUnit report."""


def resolve_executable(argv: list[str], cwd: Path | None) -> list[str]:
    """Resolve a relative program path (``.venv/bin/python``) against --cwd.

    The OS looks it up relative to *this* process's directory otherwise, which
    is not where the user pointed the run.
    """
    program = argv[0]
    if cwd is not None and ("/" in program or "\\" in program):
        candidate = (cwd / program).resolve()
        if candidate.exists() or candidate.with_suffix(".exe").exists():
            return [str(candidate), *argv[1:]]
    return argv


def run(
    command: Sequence[str], runs: int, *, cwd: Path | None, quiet: bool
) -> tuple[list[dict[str, str]], list[int], float]:
    reports: list[dict[str, str]] = []
    exit_codes: list[int] = []
    started = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="flaky-check-") as tmp:
        for index in range(1, runs + 1):
            junit_path = Path(tmp) / f"run-{index}.xml"
            argv = resolve_executable(build_command(command, junit_path), cwd)
            env = {
                **os.environ,
                "FLAKY_JUNIT_PATH": str(junit_path),
                "PLAYWRIGHT_JUNIT_OUTPUT_NAME": str(junit_path),
            }
            print(f"[{index}/{runs}] {' '.join(argv)}", file=sys.stderr, flush=True)
            completed = subprocess.run(
                argv,
                cwd=cwd,
                env=env,
                stdout=subprocess.DEVNULL if quiet else None,
                stderr=subprocess.DEVNULL if quiet else None,
                # npx and friends are .cmd shims on Windows.
                shell=os.name == "nt" and not Path(argv[0]).suffix,
                check=False,
            )
            exit_codes.append(completed.returncode)
            if not junit_path.exists():
                raise NoReportError(
                    f"run {index} wrote no JUnit report to {junit_path}; add {{junit}} to the "
                    "command or make the test runner write one"
                )
            reports.append(parse_junit(junit_path))
    return reports, exit_codes, time.perf_counter() - started


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--runs", "-n", type=int, default=5, help="how many times (default 5)")
    parser.add_argument("--cwd", type=Path, default=None, help="directory to run the command in")
    parser.add_argument("--json", type=Path, default=None, help="also write results as JSON")
    parser.add_argument("--all", action="store_true", help="list stable tests too")
    parser.add_argument("--quiet", "-q", action="store_true", help="hide the command's output")
    parser.add_argument(
        "--no-fail-on-flaky", dest="fail_on_flaky", action="store_false",
        help="exit 0 even when flaky tests are found",
    )
    parser.add_argument("command", nargs=argparse.REMAINDER, help="test command, after --")
    args = parser.parse_args(argv)

    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("give the test command after --")
    if args.runs < 2:
        parser.error("--runs must be at least 2 to compare outcomes")

    try:
        reports, exit_codes, elapsed = run(command, args.runs, cwd=args.cwd, quiet=args.quiet)
    except NoReportError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"error: could not start {command[0]!r}: {exc}", file=sys.stderr)
        return 2

    histories = merge(reports)
    flaky = sorted(h.name for h in histories.values() if h.verdict(args.runs) == "FLAKY")
    always = sorted(h.name for h in histories.values() if h.verdict(args.runs) == "always fails")

    print()
    print(render_table(histories, args.runs, show_stable=args.all))
    print()
    print(
        f"{args.runs} runs in {elapsed:.1f}s · {len(histories)} tests · "
        f"{len(flaky)} flaky · {len(always)} always failing · "
        f"exit codes {exit_codes}"
    )

    if args.json:
        args.json.write_text(
            json.dumps(
                {
                    "command": command,
                    "runs": args.runs,
                    "exit_codes": exit_codes,
                    "flaky": flaky,
                    "always_failing": always,
                    "tests": [
                        {**asdict(h), "verdict": h.verdict(args.runs)}
                        for h in sorted(histories.values(), key=lambda h: h.name)
                    ],
                },
                indent=2,
            ),
            encoding="utf-8",
        )

    return 1 if flaky and args.fail_on_flaky else 0


if __name__ == "__main__":
    raise SystemExit(main())
