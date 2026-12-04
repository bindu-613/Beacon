"""The detail endpoint loads notes only when the client asks for them."""

from __future__ import annotations

from collections.abc import Callable

from fastapi.testclient import TestClient
from sqlalchemy import Engine, event


def _statements(engine: Engine, action: Callable[[], object]) -> list[str]:
    captured: list[str] = []

    def before_cursor_execute(conn, cursor, statement, parameters, context, executemany):
        captured.append(statement)

    event.listen(engine, "before_cursor_execute", before_cursor_execute)
    try:
        action()
    finally:
        event.remove(engine, "before_cursor_execute", before_cursor_execute)
    return captured


def _incident_with_notes(client: TestClient, make_incident) -> dict:
    incident = make_incident()
    note = client.post(
        f"/api/v1/incidents/{incident['id']}/notes",
        json={"body": "Rolled back deploy 4821.", "author": "dana"},
    )
    assert note.status_code == 201
    return incident


def test_detail_without_include_never_queries_notes(
    client: TestClient, make_incident, engine: Engine
) -> None:
    incident = _incident_with_notes(client, make_incident)

    body: dict = {}
    statements = _statements(
        engine,
        lambda: body.update(client.get(f"/api/v1/incidents/{incident['id']}").json()),
    )

    assert not any("incident_notes" in statement for statement in statements), statements
    assert len(statements) == 1, statements
    assert body["notes"] == []


def test_detail_with_include_loads_notes_eagerly(
    client: TestClient, make_incident, engine: Engine
) -> None:
    incident = _incident_with_notes(client, make_incident)

    body: dict = {}
    statements = _statements(
        engine,
        lambda: body.update(
            client.get(f"/api/v1/incidents/{incident['id']}?include=notes").json()
        ),
    )

    note_queries = [s for s in statements if "incident_notes" in s]
    assert len(note_queries) == 1, statements
    assert len(statements) == 2, "one incident query plus one eager notes query"
    assert [note["body"] for note in body["notes"]] == ["Rolled back deploy 4821."]
