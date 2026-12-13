"""Which X-Forwarded-For entry the rate limiter trusts (TRUSTED_PROXY_HOPS)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.rate_limit import ClientAddress, resolve_client_address
from app.db.session import get_db
from app.main import create_app

PEER = "10.0.0.5"

# Browser 203.0.113.7 -> edge 10.1.0.1 -> nginx 10.2.0.2 -> API; each proxy appends.
CHAIN = "203.0.113.7, 10.1.0.1, 10.2.0.2"


def resolve(header: str | None, *, hops: int, trusted: bool = True) -> ClientAddress:
    return resolve_client_address(header, PEER, trusted_proxy=trusted, hops=hops)


@pytest.mark.parametrize(
    ("hops", "expected"),
    [(0, "10.2.0.2"), (1, "10.1.0.1"), (2, "203.0.113.7")],
)
def test_hops_count_from_the_right(hops: int, expected: str) -> None:
    assert resolve(CHAIN, hops=hops) == ClientAddress(expected, "forwarded")


def test_a_forged_leftmost_entry_is_never_used() -> None:
    # The client prepends a fake address; with two trusted hops the real one wins.
    forged = f"1.2.3.4, {CHAIN}"
    assert resolve(forged, hops=2).address == "203.0.113.7"
    assert resolve(forged, hops=0).address == "10.2.0.2"


def test_missing_header_falls_back_to_the_peer() -> None:
    assert resolve(None, hops=0) == ClientAddress(PEER, "peer:no-header")
    assert resolve("  ", hops=1) == ClientAddress(PEER, "peer:no-header")


def test_a_header_shorter_than_the_hops_falls_back_to_the_peer() -> None:
    # Only one entry: a client may have sent it, so it cannot be trusted at hops=1.
    assert resolve("203.0.113.7", hops=1) == ClientAddress(PEER, "peer:short-header")


@pytest.mark.parametrize("entry", ["unknown", "not-an-ip", "203.0.113.7:8080", "", "999.1.1.1"])
def test_an_invalid_entry_falls_back_to_the_peer(entry: str) -> None:
    header = f"203.0.113.7, {entry}"
    assert resolve(header, hops=0) == ClientAddress(PEER, "peer:invalid-entry")


def test_addresses_are_normalised() -> None:
    assert resolve("2001:DB8:0:0::1", hops=0).address == "2001:db8::1"


def test_untrusted_proxy_ignores_the_header() -> None:
    assert resolve(CHAIN, hops=2, trusted=False) == ClientAddress(PEER, "peer")


def test_missing_peer_is_unknown() -> None:
    assert resolve_client_address(None, None, trusted_proxy=True) == ClientAddress(
        "unknown", "peer:no-header"
    )


@pytest.mark.parametrize("hops", [-1, 11])
def test_hops_are_bounded(hops: int) -> None:
    with pytest.raises(ValueError):
        Settings(trusted_proxy_hops=hops)


def test_the_middleware_budgets_by_the_hop_it_is_told_to_trust(db_session: Session) -> None:
    settings = Settings(
        rate_limit_write_requests=1,
        rate_limit_insight_requests=0,
        trusted_proxy=True,
        trusted_proxy_hops=2,
    )
    application = create_app(settings)
    application.dependency_overrides[get_db] = lambda: db_session
    incident = {"title": "Checkout latency spike", "reporter": "dana"}

    with TestClient(application) as client:
        # Two visitors behind the same two proxies: same right-hand entries.
        alice = {"X-Forwarded-For": "203.0.113.7, 10.1.0.1, 10.2.0.2"}
        bob = {"X-Forwarded-For": "198.51.100.9, 10.1.0.1, 10.2.0.2"}
        alice_forged = {"X-Forwarded-For": "9.9.9.9, 203.0.113.7, 10.1.0.1, 10.2.0.2"}

        assert client.post("/api/v1/incidents", json=incident, headers=alice).status_code == 201
        assert client.post("/api/v1/incidents", json=incident, headers=bob).status_code == 201
        assert (
            client.post("/api/v1/incidents", json=incident, headers=alice_forged).status_code
            == 429
        )
