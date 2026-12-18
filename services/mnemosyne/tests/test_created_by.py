import sqlite3
from contextlib import closing

import pytest
import service
from config import settings
from db import get_connection, init_db
from fastapi.testclient import TestClient


def assert_issue_creator(client, headers, creator):
    response = client.get("/api/v1/issues/COM-1", headers=headers)
    assert response.status_code == 200
    assert response.json()["created_by"] == creator

    response = client.get("/api/v1/issues", headers=headers)
    assert response.status_code == 200
    assert response.json()["items"][0]["created_by"] == creator

    with closing(get_connection(settings.db_path)) as conn:
        rows = conn.execute(
            "SELECT actor FROM issue_history WHERE issue_id='COM-1' AND field='created'"
        ).fetchall()
    assert [row["actor"] for row in rows] == [creator]


def test_create_sets_created_by_from_actor_and_default(client: TestClient, headers):
    response = client.post("/api/v1/issues", json={"title": "First"}, headers=headers)
    assert response.status_code == 201
    assert response.json() == {
        "identifier": "COM-1",
        "url": None,
        "created_by": "elara",
    }
    assert_issue_creator(client, headers, "elara")


def test_create_sets_created_by_from_x_actor_header(client: TestClient, headers):
    response = client.post(
        "/api/v1/issues",
        json={"title": "First"},
        headers={**headers, "X-Actor": "Alice"},
    )
    assert response.status_code == 201
    assert response.json()["created_by"] == "Alice"
    assert_issue_creator(client, headers, "Alice")


def test_mutation_responses_preserve_creator(client: TestClient, headers):
    response = client.post(
        "/api/v1/issues", json={"title": "First"}, headers={**headers, "X-Actor": "Bob"}
    )
    assert response.status_code == 201

    for endpoint, body in [
        ("state", {"state": "In Progress"}),
        ("priority", {"priority": 2}),
        ("labels", {"label": "agent:macbook"}),
    ]:
        response = client.post(
            f"/api/v1/issues/COM-1/{endpoint}",
            json=body,
            headers={**headers, "X-Actor": "Alice"},
        )
        assert response.status_code == 200
        assert response.json()["created_by"] == "Bob"


def test_reentrant_update_state_returns_without_recursion(
    client: TestClient, headers, monkeypatch
):
    response = client.post("/api/v1/issues", json={"title": "Reentrant"}, headers=headers)
    assert response.status_code == 201

    calls = []

    def fake_propagate(target, started_at):
        calls.append((target, started_at))
        if len(calls) > 1:
            raise AssertionError("re-entrant propagation recursed")
        nested = service.update_state("COM-1", "In Progress")
        assert nested == {"identifier": "COM-1", "state": "In Progress"}

    monkeypatch.setattr(service, "_propagate_parent_started_at", fake_propagate)

    result = service.update_state("COM-1", "In Progress")
    assert result == {"identifier": "COM-1", "state": "In Progress"}
    assert len(calls) == 1

    with closing(get_connection(settings.db_path)) as conn:
        issue = conn.execute(
            "SELECT state, created_by FROM issues WHERE id='COM-1'"
        ).fetchone()
        history = conn.execute(
            "SELECT old_value, new_value FROM issue_history "
            "WHERE issue_id='COM-1' AND field='state'"
        ).fetchall()

    assert dict(issue) == {"state": "In Progress", "created_by": "elara"}
    assert [tuple(row) for row in history] == [("Backlog", "In Progress")]


def test_migration_adds_column_and_backfills_legacy_db(db_path):
    with closing(sqlite3.connect(db_path)) as conn:
        conn.executescript("""
            CREATE TABLE issues (
                id TEXT PRIMARY KEY, title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '', state TEXT NOT NULL DEFAULT 'Backlog',
                priority INTEGER, parent_id TEXT, url TEXT, created_at TEXT,
                started_at TEXT, completed_at TEXT, assignee TEXT, linear_id TEXT
            );
            CREATE TABLE issue_history (
                id TEXT PRIMARY KEY, issue_id TEXT NOT NULL, field TEXT NOT NULL,
                old_value TEXT, new_value TEXT, actor TEXT, at TEXT,
                FOREIGN KEY(issue_id) REFERENCES issues(id) ON DELETE CASCADE
            );
            INSERT INTO issues (id, title) VALUES
                ('COM-1', 'Legacy'), ('COM-2', 'No history');
            INSERT INTO issue_history (id, issue_id, field, actor, at) VALUES
                ('1', 'COM-1', 'created', 'later-creator', '2025-01-02T00:00:00'),
                ('2', 'COM-1', 'created', 'legacy-creator', '2025-01-01T00:00:00'),
                ('3', 'COM-1', 'created', '', '2024-12-31T00:00:00'),
                ('4', 'COM-1', 'created', NULL, '2024-12-30T00:00:00'),
                ('5', 'COM-1', 'state', 'earlier-editor', '2024-12-29T00:00:00'),
                ('6', 'COM-1', 'state', 'someone', '2025-01-03T00:00:00');
            """)

    init_db(db_path)

    with closing(sqlite3.connect(db_path)) as conn:
        assert "created_by" in {
            row[1] for row in conn.execute("PRAGMA table_info(issues)")
        }
        query = "SELECT id, created_by FROM issues"
        assert dict(conn.execute(query)) == {"COM-1": "legacy-creator", "COM-2": None}
        conn.execute("UPDATE issues SET created_by='manual' WHERE id='COM-1'")
        conn.commit()

        init_db(db_path)

        assert dict(conn.execute(query)) == {"COM-1": "manual", "COM-2": None}


def test_import_accepts_created_by_and_defaults(client: TestClient, headers):
    path = "/api/v1/issues"
    response = client.post(
        f"{path}/import",
        json={
            "issues": [
                {"identifier": "COM-1", "title": "A", "created_by": "importer"},
                {"identifier": "COM-2", "title": "B"},
            ]
        },
        headers=headers,
    )
    assert response.status_code == 200
    assert (
        client.get(f"{path}/COM-1", headers=headers).json()["created_by"] == "importer"
    )
    assert client.get(f"{path}/COM-2", headers=headers).json()["created_by"] == "elara"

    response = client.post(
        f"{path}/import",
        json={
            "issues": [{"identifier": "COM-1", "title": "A", "created_by": "updated"}]
        },
        headers=headers,
    )
    assert response.status_code == 200
    assert (
        client.get(f"{path}/COM-1", headers=headers).json()["created_by"] == "updated"
    )


@pytest.mark.parametrize(
    "creator_fields", [{}, {"created_by": ""}], ids=["missing", "empty"]
)
def test_reimport_preserves_creator(client: TestClient, headers, creator_fields):
    path = "/api/v1/issues"
    created = client.post(
        path, json={"title": "Original"}, headers={**headers, "X-Actor": "alice"}
    )
    assert created.status_code == 201
    identifier = created.json()["identifier"]

    response = client.post(
        f"{path}/import",
        json={
            "issues": [
                {
                    "identifier": identifier,
                    "title": "Revised",
                    "state": "In Progress",
                    **creator_fields,
                }
            ]
        },
        headers=headers,
    )
    assert response.status_code == 200
    issue = client.get(f"{path}/{identifier}", headers=headers).json()
    assert issue["title"] == "Revised"
    assert issue["state"] == "In Progress"
    assert issue["created_by"] == "alice"
