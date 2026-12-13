"""The E2E reset route exists only when E2E_MODE is on, and never in production."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.e2e import E2E_SEED_COUNT
from app.core.config import Settings
from app.db.session import get_db
from app.main import create_app
from app.models.incident import Incident

RESET = "/api/v1/__e2e__/reset"
REPO_ROOT = Path(__file__).resolve().parents[2]


@contextmanager
def app_client(db_session: Session, **overrides: object) -> Iterator[TestClient]:
    settings = Settings(
        rate_limit_insight_requests=0, rate_limit_write_requests=0, **overrides
    )
    application = create_app(settings)
    application.dependency_overrides[get_db] = lambda: db_session
    with TestClient(application) as client:
        yield client


def test_reset_route_is_absent_by_default(db_session: Session) -> None:
    assert Settings().e2e_mode is False
    with app_client(db_session) as client:
        response = client.post(RESET)
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


def test_reset_route_is_absent_from_the_openapi_schema_by_default(db_session: Session) -> None:
    with app_client(db_session) as client:
        paths = client.get("/openapi.json").json()["paths"]
    assert not any("__e2e__" in path for path in paths)


def test_reset_wipes_and_reseeds_in_e2e_mode(db_session: Session) -> None:
    with app_client(db_session, e2e_mode=True) as client:
        created = client.post(
            "/api/v1/incidents",
            json={"title": "Left over from a test", "reporter": "e2e", "severity": "sev4"},
        )
        assert created.status_code == 201

        response = client.post(RESET)
        assert response.status_code == 200
        assert response.json()["incidents"] == E2E_SEED_COUNT

        leftover = client.get("/api/v1/incidents", params={"q": "Left over from a test"})
        assert leftover.json()["total"] == 0

    total = db_session.scalar(select(func.count()).select_from(Incident))
    assert total == E2E_SEED_COUNT


def test_reset_is_repeatable(db_session: Session) -> None:
    with app_client(db_session, e2e_mode=True) as client:
        first = client.post(RESET).json()
        second = client.post(RESET).json()
    assert first == second


@pytest.mark.parametrize("environment", ["production", "prod", " Production "])
def test_e2e_mode_refuses_to_start_in_production(environment: str) -> None:
    settings = Settings(e2e_mode=True, environment=environment)
    with pytest.raises(RuntimeError, match="E2E_MODE"):
        create_app(settings)


@pytest.mark.parametrize("config_file", ["render.yaml", "docker-compose.prod.yml"])
def test_deployment_configs_never_set_e2e_mode(config_file: str) -> None:
    text = (REPO_ROOT / config_file).read_text(encoding="utf-8")
    assert "E2E_MODE" not in text.upper()
