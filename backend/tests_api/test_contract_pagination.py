"""Pagination over HTTP, scoped to a unique service so seed data never interferes."""

from __future__ import annotations

import httpx
import pytest

from tests_api.conftest import API
from tests_api.contracts import IncidentPage, assert_error


@pytest.fixture()
def five_incidents(make_incident, unique) -> str:
    service = unique("svc").replace(" ", "-")
    for index in range(5):
        make_incident(title=f"Paged incident {index} {service}", service=service)
    return service


def _page(api: httpx.Client, **params: object) -> IncidentPage:
    response = api.get(f"{API}/incidents", params=params)
    assert response.status_code == 200, response.text
    return IncidentPage.model_validate(response.json())


def test_pages_cover_every_row_exactly_once(api: httpx.Client, five_incidents: str) -> None:
    first = _page(api, service=five_incidents, limit=2, offset=0)
    second = _page(api, service=five_incidents, limit=2, offset=2)
    third = _page(api, service=five_incidents, limit=2, offset=4)

    assert (first.total, second.total, third.total) == (5, 5, 5)
    assert [len(p.items) for p in (first, second, third)] == [2, 2, 1]
    assert (first.limit, first.offset, third.offset) == (2, 0, 4)

    ids = [item.id for page in (first, second, third) for item in page.items]
    assert len(ids) == len(set(ids)) == 5


def test_offset_past_the_end_is_an_empty_page(api: httpx.Client, five_incidents: str) -> None:
    page = _page(api, service=five_incidents, limit=2, offset=10)
    assert page.items == [] and page.total == 5


def test_sort_order_is_honoured(api: httpx.Client, five_incidents: str) -> None:
    ascending = _page(api, service=five_incidents, sort="created_at", order="asc")
    descending = _page(api, service=five_incidents, sort="created_at", order="desc")
    assert [i.id for i in ascending.items] == [i.id for i in reversed(descending.items)]


def test_default_page_size_is_25(api: httpx.Client) -> None:
    assert _page(api).limit == 25


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 101}, {"offset": -1}])
def test_out_of_range_paging_is_422(api: httpx.Client, params: dict) -> None:
    assert_error(api.get(f"{API}/incidents", params=params), 422, "validation_error")
