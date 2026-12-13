"""The limiter's startup line and the RATE_LIMIT_DEBUG diagnostic (masked addresses)."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.logging import JsonFormatter
from app.core.rate_limit import mask_address, mask_forwarded_for
from app.db.session import get_db
from app.main import create_app

SALT = b"0123456789abcdef"
INCIDENT = {"title": "Checkout latency spike", "reporter": "dana"}
REAL_ADDRESSES = ("203.0.113.7", "198.51.100.9", "10.1.0.1", "10.2.0.2")


class _Capture(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.records: list[logging.LogRecord] = []
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)
        # Formatted now, while the request ID context is still set.
        self.lines.append(JsonFormatter().format(record))

    def json_events(self, name: str) -> list[dict]:
        parsed = [json.loads(line) for line in self.lines]
        return [p for p in parsed if p.get("event") == name]

    def events(self, name: str) -> list[logging.LogRecord]:
        return [r for r in self.records if getattr(r, "event", None) == name]


@pytest.fixture()
def captured() -> Iterator[_Capture]:
    # create_app reinstalls the root handlers, so capture on the named loggers.
    handler = _Capture()
    loggers = [logging.getLogger(n) for n in ("incident_tracker.http", "incident_tracker.app")]
    for log in loggers:
        log.addHandler(handler)
    yield handler
    for log in loggers:
        log.removeHandler(handler)


def _client(db_session: Session, **overrides: object) -> TestClient:
    settings = Settings(
        **{
            "rate_limit_write_requests": 60,
            "rate_limit_insight_requests": 10,
            "trusted_proxy": True,
            **overrides,
        }
    )
    application = create_app(settings)
    application.dependency_overrides[get_db] = lambda: db_session
    return TestClient(application)


def test_mask_ipv4_keeps_a_prefix_and_a_hash() -> None:
    masked = mask_address("203.0.113.7", SALT)
    assert masked.startswith("203.0.x.x#")
    assert "113" not in masked
    assert mask_address("203.0.113.7", SALT) == masked  # stable within a process
    assert mask_address("203.0.113.8", SALT) != masked  # different address, different hash


def test_mask_ipv6_and_invalid_values() -> None:
    assert mask_address("2001:db8:1234::1", SALT).startswith("2001:db8::/32#")
    assert mask_address("not-an-ip", SALT).startswith("invalid#")
    assert mask_address(None, SALT) == "none"


def test_the_salt_changes_the_hash() -> None:
    assert mask_address("203.0.113.7", SALT) != mask_address("203.0.113.7", b"other-salt")


def test_mask_forwarded_for_keeps_order_and_hides_every_entry() -> None:
    masked = mask_forwarded_for("203.0.113.7, 10.1.0.1", SALT)
    first, second = masked.split(", ")
    assert first.startswith("203.0.x.x#") and second.startswith("10.1.x.x#")
    assert mask_forwarded_for(None, SALT) == "none"


def test_startup_logs_the_limiter_settings(db_session: Session, captured: _Capture) -> None:
    _client(db_session, trusted_proxy_hops=2)
    [line] = captured.events("rate_limit_config")
    assert (line.write_requests, line.insight_requests, line.window_seconds) == (60, 10, 60)
    assert (line.trusted_proxy, line.trusted_proxy_hops, line.debug) == (True, 2, False)


def test_debug_lines_are_off_by_default(db_session: Session, captured: _Capture) -> None:
    with _client(db_session) as client:
        client.post("/api/v1/incidents", json=INCIDENT, headers={"X-Forwarded-For": "203.0.113.7"})
    assert captured.events("rate_limit_debug") == []


def test_debug_line_shows_the_masked_key_and_chain(
    db_session: Session, captured: _Capture
) -> None:
    chain = "198.51.100.9, 203.0.113.7, 10.1.0.1, 10.2.0.2"
    with _client(db_session, rate_limit_debug=True, trusted_proxy_hops=2) as client:
        client.post("/api/v1/incidents", json=INCIDENT, headers={"X-Forwarded-For": chain})
        client.get("/api/v1/incidents")  # reads are not budgeted, so not logged

    [line] = captured.events("rate_limit_debug")
    assert line.bucket == "write"
    assert line.key_source == "forwarded"
    assert line.client_key.startswith("203.0.x.x#")
    assert line.xff_entries == 4
    assert line.trusted_proxy_hops == 2

    [logged] = captured.json_events("rate_limit_debug")
    assert logged["request_id"]
    rendered = json.dumps(logged)
    for address in REAL_ADDRESSES:
        assert address not in rendered, f"{address} logged in full"


def test_debug_line_explains_a_fallback(db_session: Session, captured: _Capture) -> None:
    with _client(db_session, rate_limit_debug=True, trusted_proxy_hops=1) as client:
        client.post("/api/v1/incidents", json=INCIDENT, headers={"X-Forwarded-For": "203.0.113.7"})
    [line] = captured.events("rate_limit_debug")
    assert line.key_source == "peer:short-header"
