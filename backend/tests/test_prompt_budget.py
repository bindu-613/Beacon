"""The note budget counts the rendered prefix and keeps an exact fit."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

from app.ai.prompts import TRUNCATION_MARKER
from app.core.config import Settings
from app.services.insight_service import _incident_notes

CREATED_AT = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
PREFIX = "[2026-01-01T10:00:00+00:00] dana (update): "


def _note(body: str) -> SimpleNamespace:
    return SimpleNamespace(
        created_at=CREATED_AT, author="dana", note_type="update", body=body
    )


def _incident(*notes: SimpleNamespace) -> SimpleNamespace:
    return SimpleNamespace(notes=list(notes))


def _settings(context_chars: int, note_chars: int = 1000) -> Settings:
    return Settings(
        _env_file=None,
        llm_max_context_chars=context_chars,
        llm_max_note_chars=note_chars,
    )


def test_a_note_that_exactly_fills_the_budget_is_included() -> None:
    body = "x" * 60
    line = PREFIX + body
    rendered, truncated = _incident_notes(
        None, _incident(_note(body)), _settings(len(line))
    )

    assert rendered == [line]
    assert truncated is False


def test_one_character_over_the_budget_shortens_the_note() -> None:
    body = "x" * 60
    line = PREFIX + body
    rendered, truncated = _incident_notes(
        None, _incident(_note(body)), _settings(len(line) - 1)
    )

    assert len(rendered) == 1
    assert len(rendered[0]) <= len(line) - 1
    assert rendered[0].startswith(PREFIX)
    assert truncated is True


def test_the_prefix_is_counted_in_the_budget() -> None:
    body = "x" * 100
    settings = _settings(len(PREFIX) + 30)
    rendered, _ = _incident_notes(None, _incident(_note(body)), settings)

    assert rendered[0] == PREFIX + body[: 30 - len(TRUNCATION_MARKER)] + TRUNCATION_MARKER
    assert len(rendered[0]) <= settings.llm_max_context_chars
    assert body not in rendered[0], "the body alone fits, the prefix pushes it over"


def test_notes_that_do_not_fit_are_dropped_not_partially_rendered() -> None:
    first = _note("a" * 20)
    second = _note("b" * 200)
    budget = len(PREFIX) + 25
    rendered, truncated = _incident_notes(
        None, _incident(first, second), _settings(budget)
    )

    assert len(rendered) == 1
    assert rendered[0].endswith("a" * 20)
    assert truncated is True


def test_truncation_flag_is_false_when_everything_fits() -> None:
    rendered, truncated = _incident_notes(
        None,
        _incident(_note("short one"), _note("short two")),
        _settings(10_000),
    )

    assert len(rendered) == 2
    assert truncated is False
