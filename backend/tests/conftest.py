"""Make app.* importable in tests and expose shared fixtures."""

from __future__ import annotations

import socket
from collections.abc import Callable, Iterator

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401  (registers all mappers)
from app.core.config import get_settings
from app.db.base import Base
from app.db.session import get_db
from app.main import create_app


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail loudly if a test opens a real connection (LLM providers included).

    Two layers, because the demo must stay reproducible offline:

    * httpx never dispatches a request to an actual transport, so mocked or
      accidentally-unmocked provider calls fail with the URL in the message;
    * outbound connects only succeed for loopback, which catches anything that
      bypasses httpx (raw sockets, ``urllib``, a provider SDK). Loopback stays
      open because asyncio builds its event loop from a local socketpair; no
      test reaches anything beyond 127.0.0.1 either way.

    TestClient talks to the app in-process through ASGITransport, which does
    not go through either layer, so the suite itself is unaffected.
    """

    def _blocked_request(self, request):
        raise RuntimeError(f"network access is disabled in tests: {request.url}")

    def _is_loopback(address: object) -> bool:
        # A path means a unix socket (process-local); host "" binds any local one.
        if isinstance(address, (str, bytes)):
            return True
        host = address[0] if isinstance(address, tuple) and address else ""
        return host in {"127.0.0.1", "::1", "localhost", ""}

    def _refuse(address: object) -> RuntimeError:
        return RuntimeError(f"network access is disabled in tests: connect to {address!r}")

    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex
    real_create_connection = socket.create_connection

    def _connect(self, address, *args, **kwargs):
        if _is_loopback(address):
            return real_connect(self, address, *args, **kwargs)
        raise _refuse(address)

    def _connect_ex(self, address, *args, **kwargs):
        if _is_loopback(address):
            return real_connect_ex(self, address, *args, **kwargs)
        raise _refuse(address)

    def _create_connection(address, *args, **kwargs):
        if _is_loopback(address):
            return real_create_connection(address, *args, **kwargs)
        raise _refuse(address)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", _blocked_request)
    monkeypatch.setattr(socket.socket, "connect", _connect)
    monkeypatch.setattr(socket.socket, "connect_ex", _connect_ex)
    monkeypatch.setattr(socket, "create_connection", _create_connection)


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
    # Budgets stay off for the shared client so unrelated suites are unaffected;
    # tests/test_rate_limit.py builds its own app with explicit limits.
    settings = get_settings().model_copy(
        update={"rate_limit_insight_requests": 0, "rate_limit_write_requests": 0}
    )
    application = create_app(settings)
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
