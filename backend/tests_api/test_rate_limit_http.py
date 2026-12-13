"""The real limiter over HTTP: 429, Retry-After, separate buckets, unlimited reads.

The limits must match the stack's settings. They are read from the same
environment variables compose passes to the API; when a bucket is 0 (off, as
in the Playwright stack) its tests are skipped with the reason.

Requests that exhaust a budget target a random incident ID, so they answer 404
and leave no rows behind: the limiter counts them before routing.
"""

from __future__ import annotations

import os
import uuid

import httpx
import pytest

from tests_api.conftest import API, fresh_client_ip
from tests_api.contracts import assert_error

WINDOW = int(os.environ.get("RATE_LIMIT_WINDOW_SECONDS", "60"))
WRITE_LIMIT = int(os.environ.get("RATE_LIMIT_WRITE_REQUESTS", "60"))
INSIGHT_LIMIT = int(os.environ.get("RATE_LIMIT_INSIGHT_REQUESTS", "10"))

needs_write_limit = pytest.mark.skipif(WRITE_LIMIT <= 0, reason="write bucket is off (0)")
needs_insight_limit = pytest.mark.skipif(INSIGHT_LIMIT <= 0, reason="insight bucket is off (0)")


def _spend_writes(api: httpx.Client, count: int) -> None:
    for _ in range(count):
        response = api.patch(f"{API}/incidents/{uuid.uuid4()}", json={"severity": "sev4"})
        assert response.status_code == 404, response.text


def _spend_insights(api: httpx.Client, count: int) -> None:
    for _ in range(count):
        response = api.post(f"{API}/incidents/{uuid.uuid4()}/insights", json={"kind": "summary"})
        assert response.status_code == 404, response.text


def _assert_rate_limited(response: httpx.Response) -> None:
    body = assert_error(response, 429, "rate_limited")
    retry_after = int(response.headers["retry-after"])
    assert 1 <= retry_after <= WINDOW
    assert str(retry_after) in str(body.detail)


@needs_write_limit
def test_writes_over_the_budget_get_429_with_retry_after(api: httpx.Client) -> None:
    _spend_writes(api, WRITE_LIMIT)
    _assert_rate_limited(api.patch(f"{API}/incidents/{uuid.uuid4()}", json={"severity": "sev4"}))


@needs_write_limit
def test_reads_and_health_stay_open_for_a_limited_client(api: httpx.Client) -> None:
    _spend_writes(api, WRITE_LIMIT)
    assert api.post(f"{API}/incidents", json={}).status_code == 429
    assert api.get(f"{API}/incidents").status_code == 200
    assert api.get("/health").status_code == 200


@needs_write_limit
def test_budgets_are_per_client_address(api: httpx.Client) -> None:
    _spend_writes(api, WRITE_LIMIT)
    assert api.delete(f"{API}/incidents/{uuid.uuid4()}").status_code == 429

    other = {"X-Forwarded-For": fresh_client_ip()}
    response = api.delete(f"{API}/incidents/{uuid.uuid4()}", headers=other)
    assert response.status_code == 404


@needs_insight_limit
def test_insight_generation_has_its_own_smaller_budget(api: httpx.Client) -> None:
    _spend_insights(api, INSIGHT_LIMIT)
    _assert_rate_limited(
        api.post(f"{API}/incidents/{uuid.uuid4()}/insights", json={"kind": "summary"})
    )
    # The general write bucket is untouched.
    response = api.patch(f"{API}/incidents/{uuid.uuid4()}", json={"severity": "sev4"})
    assert response.status_code == 404


@needs_write_limit
def test_a_spoofed_forwarded_prefix_does_not_buy_a_new_budget(
    api: httpx.Client, client_ip: str
) -> None:
    _spend_writes(api, WRITE_LIMIT)
    # Only the last hop counts, so prepending addresses changes nothing.
    spoofed = {"X-Forwarded-For": f"{fresh_client_ip()}, {client_ip}"}
    response = api.patch(
        f"{API}/incidents/{uuid.uuid4()}", json={"severity": "sev4"}, headers=spoofed
    )
    assert response.status_code == 429
