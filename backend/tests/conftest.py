"""Make app.* importable in tests and expose shared fixtures."""

from __future__ import annotations

from collections.abc import Callable, Iterator

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401  (registers all mappers)
from app.db.base import Base
from app.db.session import get_db
from app.main import create_app


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail loudly if a test tries a real HTTP call (LLM providers included).

    TestClient talks to the app in-process through ASGITransport, which does
    not go through HTTPTransport, so only genuine network calls are blocked.
    """

    def _blocked(self, request):
        raise RuntimeError(f"network access is disabled in tests: {request.url}")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", _blocked)


@pytest.fixture()
def engine() -> Iterator[Engine]:
    test_engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    # Match the runtime engine: SQLite needs the pragma for ON DELETE CASCADE.
    @event.listens_for(test_engine, "connect")
    def _sqlite_fk_on(dbapi_connection, _record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(test_engine)
    try:
        yield test_engine
    finally:
        Base.metadata.drop_all(test_engine)
        test_engine.dispose()


@pytest.fixture()
def db_session(engine: Engine) -> Iterator[Session]:
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with factory() as session:
        yield session


@pytest.fixture()
def client(db_session: Session) -> Iterator[TestClient]:
    application = create_app()
    application.dependency_overrides[get_db] = lambda: db_session
    with TestClient(application) as test_client:
        yield test_client
    application.dependency_overrides.clear()


@pytest.fixture()
def make_incident(client: TestClient) -> Callable[..., dict]:
    def _make(**overrides) -> dict:
        payload: dict[str, object] = {
            "title": "Checkout latency spike",
            "reporter": "dana.whitfield@support",
            "service": "core-api",
            "severity": "sev2",
        }
        payload.update(overrides)
        response = client.post("/api/v1/incidents", json=payload)
        assert response.status_code == 201, response.text
        return response.json()

    return _make
