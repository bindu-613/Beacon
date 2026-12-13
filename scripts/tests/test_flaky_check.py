"""Unit tests for scripts/flaky_check.py (run: pytest scripts/tests)."""

from __future__ import annotations

import json
import sys
import textwrap
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import flaky_check as fc  # noqa: E402

JUNIT = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="s">
  <testcase classname="tests.test_a" name="test_ok"/>
  <testcase classname="tests.test_a" name="test_bad"><failure message="boom"/></testcase>
  <testcase classname="tests.test_a" name="test_err"><error message="boom"/></testcase>
  <testcase classname="tests.test_a" name="test_skip"><skipped/></testcase>
</testsuite></testsuites>
"""


def test_parse_junit_maps_each_outcome(tmp_path: Path) -> None:
    report = tmp_path / "r.xml"
    report.write_text(JUNIT, encoding="utf-8")
    assert fc.parse_junit(report) == {
        "tests.test_a::test_ok": "passed",
        "tests.test_a::test_bad": "failed",
        "tests.test_a::test_err": "failed",
        "tests.test_a::test_skip": "skipped",
    }


def test_a_failed_attempt_wins_within_one_report(tmp_path: Path) -> None:
    report = tmp_path / "r.xml"
    report.write_text(
        '<testsuite><testcase classname="c" name="t"><failure/></testcase>'
        '<testcase classname="c" name="t"/></testsuite>',
        encoding="utf-8",
    )
    assert fc.parse_junit(report) == {"c::t": "failed"}


@pytest.mark.parametrize(
    ("outcomes", "runs", "verdict"),
    [
        (["passed", "passed", "passed"], 3, "stable"),
        (["passed", "failed", "passed"], 3, "FLAKY"),
        (["failed", "failed", "failed"], 3, "always fails"),
        (["skipped", "skipped"], 2, "skipped"),
        (["passed", "passed"], 3, "missing in some runs"),
        (["failed"], 3, "fails (missing in some runs)"),
    ],
)
def test_verdicts(outcomes: list[str], runs: int, verdict: str) -> None:
    assert fc.TestHistory("t", outcomes).verdict(runs) == verdict


def test_merge_collects_outcomes_per_test() -> None:
    merged = fc.merge([{"a": "passed", "b": "passed"}, {"a": "failed"}])
    assert merged["a"].outcomes == ["passed", "failed"]
    assert merged["b"].outcomes == ["passed"]


def test_build_command_substitutes_or_appends(tmp_path: Path) -> None:
    path = tmp_path / "x.xml"
    assert fc.build_command(["run", "--out={junit}"], path) == ["run", f"--out={path}"]
    assert fc.build_command(["pytest", "-q"], path) == ["pytest", "-q", f"--junitxml={path}"]
    assert fc.build_command(["npx", "playwright", "test"], path) == ["npx", "playwright", "test"]


def test_table_puts_flaky_first_and_hides_stable_by_default() -> None:
    histories = fc.merge(
        [{"z_stable": "passed", "a_flaky": "passed"}, {"z_stable": "passed", "a_flaky": "failed"}]
    )
    table = fc.render_table(histories, 2, show_stable=False)
    assert "a_flaky" in table and "z_stable" not in table
    full = fc.render_table(histories, 2, show_stable=True).splitlines()
    assert full[2].startswith("FLAKY")


FAKE_RUNNER = textwrap.dedent(
    """
    import pathlib, sys
    counter = pathlib.Path(sys.argv[2])
    run = int(counter.read_text()) if counter.exists() else 0
    counter.write_text(str(run + 1))
    flaky = "<failure/>" if run % 2 else ""
    pathlib.Path(sys.argv[1]).write_text(
        '<testsuite>'
        '<testcase classname="m" name="stable"/>'
        f'<testcase classname="m" name="coin">{flaky}</testcase>'
        '</testsuite>'
    )
    sys.exit(1 if flaky else 0)
    """
)


def test_end_to_end_reports_the_flaky_test(tmp_path: Path, capsys) -> None:
    runner = tmp_path / "runner.py"
    runner.write_text(FAKE_RUNNER, encoding="utf-8")
    out = tmp_path / "result.json"

    code = fc.main(
        [
            "--runs", "4", "--quiet", "--json", str(out), "--",
            sys.executable, str(runner), "{junit}", str(tmp_path / "count"),
        ]
    )

    assert code == 1
    result = json.loads(out.read_text(encoding="utf-8"))
    assert result["flaky"] == ["m::coin"]
    assert result["exit_codes"] == [0, 1, 0, 1]
    assert "1 flaky" in capsys.readouterr().out


def test_missing_report_is_exit_code_2(tmp_path: Path) -> None:
    code = fc.main(["--runs", "2", "--quiet", "--", sys.executable, "-c", "pass"])
    assert code == 2


def test_no_fail_on_flaky_exits_zero(tmp_path: Path) -> None:
    runner = tmp_path / "runner.py"
    runner.write_text(FAKE_RUNNER, encoding="utf-8")
    code = fc.main(
        [
            "--runs", "2", "--quiet", "--no-fail-on-flaky", "--",
            sys.executable, str(runner), "{junit}", str(tmp_path / "count"),
        ]
    )
    assert code == 0


def test_unknown_program_is_exit_code_2() -> None:
    assert fc.main(["--runs", "2", "--quiet", "--", "./no-such-test-runner"]) == 2


def test_relative_program_resolves_against_cwd(tmp_path: Path) -> None:
    program = tmp_path / "bin" / "runner.py"
    program.parent.mkdir()
    program.write_text("", encoding="utf-8")
    argv = fc.resolve_executable(["bin/runner.py", "-x"], tmp_path)
    assert argv == [str(program.resolve()), "-x"]
    assert fc.resolve_executable(["pytest", "-x"], tmp_path) == ["pytest", "-x"]
