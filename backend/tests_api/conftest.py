"""Fixtures for the HTTP contract suite (pytest -m api, run from backend/).

These tests talk to a *running* API over real HTTP, unlike tests/ which runs
the app in-process with the network blocked. Point API_BASE_URL at the API
container directly (default http://127.0.0.1:8010, the compose port), not at
nginx: the API trusts X-Forwarded-For there, so each test can claim its own
client address and therefore its own rate-limit budget.

Only loopback targets are allowed unless API_TESTS_ALLOW_REMOTE=1, so a typo
cannot point the rate-limit tests at a deployed demo.
"""

from __future__ import annotations

import ipaddress
import os
import random
import uuid
from collections.abc import Callable, Iterator
from urllib.parse import urlparse

import httpx
import pytest

BASE_URL = os.environ.get("API_BASE_URL", "http://127.0.0.1:8010").rstrip("/")
API = "/api/v1"


def _is_loopback(url: str) -> bool:
    host = urlparse(url).hostname or ""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        item.add_marker(pytest.mark.api)


@pytest.fixture(scope="session", autouse=True)
def _api_is_reachable() -> None:
    if not _is_loopback(BASE_URL) and os.environ.get("API_TESTS_ALLOW_REMOTE") != "1":
        pytest.exit(
            f"Refusing to run against {BASE_URL}: set API_TESTS_ALLOW_REMOTE=1 for a "
            "non-loopback target.",
            returncode=2,
        )
    try:
        response = httpx.get(f"{BASE_URL}/health", timeout=10)
    except httpx.HTTPError as exc:
        pytest.exit(f"API is not reachable at {BASE_URL}: {exc}", returncode=2)
    if response.status_code != 200:
        pytest.exit(f"API at {BASE_URL} is unhealthy: {response.status_code}", returncode=2)


def fresh_client_ip() -> str:
    """A TEST-NET-2 address, unique per call, so each test gets its own budget."""
    return f"198.51.{random.randint(0, 255)}.{random.randint(1, 254)}"


@pytest.fixture()
def client_ip() -> str:
    return fresh_client_ip()


@pytest.fixture()
def api(client_ip: str) -> Iterator[httpx.Client]:
    with httpx.Client(
        base_url=BASE_URL, timeout=30, headers={"X-Forwarded-For": client_ip}
    ) as http:
        yield http


@pytest.fixture()
def unique() -> Callable[[str], str]:
    return lambda prefix: f"{prefix} {uuid.uuid4().hex[:8]}"


@pytest.fixture()
def make_incident(api: httpx.Client, unique: Callable[[str], str]) -> Callable[..., dict]:
    def _make(**overrides: object) -> dict:
        payload: dict[str, object] = {
            "title": unique("Contract test incident"),
            "reporter": "api-tests",
            "severity": "sev3",
        }
        payload.update(overrides)
        response = api.post(f"{API}/incidents", json=payload)
        assert response.status_code == 201, response.text
        return response.json()

    return _make
