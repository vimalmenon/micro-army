import sqlite3
from contextlib import closing

import pytest
import service
from config import settings
from db import get_connection, init_db
from fastapi.testclient import TestClient


def assert_issue_creator(sqlite_client, headers, creator):
    response = sqlite_client.get("/api/v1/issues/COM-1", headers=headers)
    assert response.status_code == 200
    assert response.json()["created_by"] == creator

    response = sqlite_client.get("/api/v1/issues", headers=headers)
    assert response.status_code == 200
    assert response.json()["items"][0]["created_by"] == creator

    with closing(get_connection(settings.db_path)) as conn:
        rows = conn.execute(
            "SELECT actor FROM issue_history WHERE issue_id='COM-1' AND field='created'"
        ).fetchall()
    assert [row["actor"] for row in rows] == [creator]


def test_create_sets_created_by_from_actor_and_default(sqlite_client: TestClient, headers):
    response = sqlite_client.post(
        "/api/v1/issues", json={"title": "First", "labels": ["profile:admin"]}, headers=headers
    )
    assert response.status_code == 201
    assert response.json() == {
        "identifier": "COM-1",
        "url": None,
        "created_by": "elara",
    }
    assert_issue_creator(sqlite_client, headers, "elara")


def test_create_sets_created_by_from_x_actor_header(sqlite_client: TestClient, headers):
    response = sqlite_client.post(
        "/api/v1/issues",
        json={"title": "First", "labels": ["profile:admin"]},
        headers={**headers, "X-Actor": "Alice"},
    )
    assert response.status_code == 201
    assert response.json()["created_by"] == "Alice"
    assert_issue_creator(sqlite_client, headers, "Alice")


def test_mutation_responses_preserve_creator(sqlite_client: TestClient, headers):
    response = sqlite_client.post(
        "/api/v1/issues",
        json={"title": "First", "labels": ["profile:admin"]},
        headers={**headers, "X-Actor": "Bob"},
    )
    assert response.status_code == 201

    for endpoint, body in [
        ("state", {"state": "In Progress"}),
        ("priority", {"priority": 2}),
        ("labels", {"label": "agent:macbook"}),
    ]:
        response = sqlite_client.post(
            f"/api/v1/issues/COM-1/{endpoint}",
            json=body,
            headers={**headers, "X-Actor": "Alice"},
        )
        assert response.status_code == 200
        assert response.json()["created_by"] == "Bob"


def test_reentrant_update_state_returns_without_recursion(
    sqlite_client: TestClient, headers, monkeypatch
):
    response = sqlite_client.post(
        "/api/v1/issues", json={"title": "Reentrant", "labels": ["profile:admin"]}, headers=headers
    )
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


def test_migration_adds_column_and_backfills_legacy_db(sqlite_db_path):
    with closing(sqlite3.connect(sqlite_db_path)) as conn:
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

    init_db(sqlite_db_path)

    with closing(sqlite3.connect(sqlite_db_path)) as conn:
        assert "created_by" in {
            row[1] for row in conn.execute("PRAGMA table_info(issues)")
        }
        query = "SELECT id, created_by FROM issues"
        assert dict(conn.execute(query)) == {"COM-1": "legacy-creator", "COM-2": None}
        conn.execute("UPDATE issues SET created_by='manual' WHERE id='COM-1'")
        conn.commit()

        init_db(sqlite_db_path)

        assert dict(conn.execute(query)) == {"COM-1": "manual", "COM-2": None}


def test_import_accepts_created_by_and_defaults(sqlite_client: TestClient, headers):
    path = "/api/v1/issues"
    response = sqlite_client.post(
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
        sqlite_client.get(f"{path}/COM-1", headers=headers).json()["created_by"] == "importer"
    )
    assert sqlite_client.get(f"{path}/COM-2", headers=headers).json()["created_by"] == "elara"

    response = sqlite_client.post(
        f"{path}/import",
        json={
            "issues": [{"identifier": "COM-1", "title": "A", "created_by": "updated"}]
        },
        headers=headers,
    )
    assert response.status_code == 200
    assert (
        sqlite_client.get(f"{path}/COM-1", headers=headers).json()["created_by"] == "updated"
    )


@pytest.mark.parametrize(
    "creator_fields", [{}, {"created_by": ""}], ids=["missing", "empty"]
)
def test_reimport_preserves_creator(sqlite_client: TestClient, headers, creator_fields):
    path = "/api/v1/issues"
    created = sqlite_client.post(
        path,
        json={"title": "Original", "labels": ["profile:admin"]},
        headers={**headers, "X-Actor": "alice"},
    )
    assert created.status_code == 201
    identifier = created.json()["identifier"]

    response = sqlite_client.post(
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
    issue = sqlite_client.get(f"{path}/{identifier}", headers=headers).json()
    assert issue["title"] == "Revised"
    assert issue["state"] == "In Progress"
    assert issue["created_by"] == "alice"


def _create_parent_and_child(sqlite_client: TestClient, headers) -> None:
    response = sqlite_client.post(
        "/api/v1/issues", json={"title": "Parent", "labels": ["profile:admin"]}, headers=headers
    )
    assert response.status_code == 201
    response = sqlite_client.post(
        "/api/v1/issues",
        json={"title": "Child", "parent_id": "COM-1", "labels": ["profile:admin"]},
        headers=headers,
    )
    assert response.status_code == 201


def _install_started_at_audit(sqlite_db_path: str) -> None:
    with closing(get_connection(sqlite_db_path)) as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS started_at_audit (issue_id TEXT NOT NULL, value TEXT);
            CREATE TRIGGER IF NOT EXISTS audit_started_at
            AFTER UPDATE OF started_at ON issues
            BEGIN
                INSERT INTO started_at_audit (issue_id, value)
                VALUES (NEW.id, NEW.started_at);
            END;
            """)
        conn.commit()


def _history_snapshot(sqlite_db_path: str):
    with closing(get_connection(sqlite_db_path)) as conn:
        return [
            tuple(row)
            for row in conn.execute(
                "SELECT id, issue_id, field, old_value, new_value, actor, at "
                "FROM issue_history WHERE issue_id IN ('COM-1','COM-2') ORDER BY rowid"
            ).fetchall()
        ]


def test_propagation_writes_each_target_at_most_once(
    sqlite_client: TestClient, headers, sqlite_db_path
):
    _create_parent_and_child(sqlite_client, headers)
    _install_started_at_audit(sqlite_db_path)

    response = sqlite_client.post(
        "/api/v1/issues/COM-2/state", json={"state": "In Progress"}, headers=headers
    )
    assert response.status_code == 200

    with closing(get_connection(sqlite_db_path)) as conn:
        rows = conn.execute(
            "SELECT issue_id, value FROM started_at_audit ORDER BY rowid"
        ).fetchall()

    assert sorted(row["issue_id"] for row in rows) == ["COM-1", "COM-2"]
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["issue_id"]] = counts.get(row["issue_id"], 0) + 1
    assert all(count == 1 for count in counts.values())
    values = {row["issue_id"]: row["value"] for row in rows}
    assert values["COM-2"] is not None
    assert values["COM-1"] == values["COM-2"]


def test_propagation_does_not_call_update_state_recursively(
    sqlite_client: TestClient, headers, monkeypatch
):
    _create_parent_and_child(sqlite_client, headers)
    calls: list[tuple[str, str]] = []
    original_update_state = service.update_state

    def counting_update_state(identifier, state, *args, **kwargs):
        calls.append((identifier, state))
        return original_update_state(identifier, state, *args, **kwargs)

    monkeypatch.setattr(service, "update_state", counting_update_state)
    result = service.update_state("COM-2", "In Progress")

    assert result == {"identifier": "COM-2", "state": "In Progress"}
    assert calls == [("COM-2", "In Progress")]
    parent = sqlite_client.get("/api/v1/issues/COM-1", headers=headers)
    assert parent.status_code == 200
    assert parent.json()["started_at"] is not None


def test_second_identical_update_state_writes_nothing_and_adds_no_history(
    sqlite_client: TestClient, headers, sqlite_db_path
):
    _create_parent_and_child(sqlite_client, headers)
    first = sqlite_client.post(
        "/api/v1/issues/COM-2/state", json={"state": "In Progress"}, headers=headers
    )
    assert first.status_code == 200
    history_before = _history_snapshot(sqlite_db_path)
    with closing(get_connection(sqlite_db_path)) as conn:
        started_before = {
            row["id"]: row["started_at"]
            for row in conn.execute(
                "SELECT id, started_at FROM issues WHERE id IN ('COM-1','COM-2')"
            ).fetchall()
        }
    assert started_before["COM-1"] is not None
    assert started_before["COM-1"] == started_before["COM-2"]

    _install_started_at_audit(sqlite_db_path)
    service._propagate_parent_started_at(
        {"identifier": "COM-2", "parent_id": "COM-1"}, started_before["COM-1"]
    )
    service._propagate_parent_started_at(
        {"identifier": "COM-2", "parent_id": "COM-1"}, started_before["COM-1"]
    )
    second = sqlite_client.post(
        "/api/v1/issues/COM-2/state", json={"state": "In Progress"}, headers=headers
    )
    assert second.status_code == 200
    assert second.json()["state"] == "In Progress"

    with closing(get_connection(sqlite_db_path)) as conn:
        audit_count = conn.execute("SELECT COUNT(*) FROM started_at_audit").fetchone()[
            0
        ]
        started_after = {
            row["id"]: row["started_at"]
            for row in conn.execute(
                "SELECT id, started_at FROM issues WHERE id IN ('COM-1','COM-2')"
            ).fetchall()
        }
    assert audit_count == 0
    assert _history_snapshot(sqlite_db_path) == history_before
    assert started_after == started_before
    assert (
        sum(1 for row in history_before if row[1] == "COM-2" and row[2] == "state") == 1
    )
