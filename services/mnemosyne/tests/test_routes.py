import asyncio

import pytest
from fastapi.testclient import TestClient
from main import app


def test_health(client: TestClient):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "service": "mnemosyne",
        "status": "ok",
        "sqlite_path": response.json()["sqlite_path"],
        "wal_mode": "wal",
        "counts": {
            "issues": 0,
            "comments": 0,
            "history": 0,
            "labels": 0,
        },
    }
    assert response.json()["sqlite_path"].endswith("mnemosyne_test.db")


def test_metrics(client: TestClient):
    response = client.get("/metrics")

    assert response.status_code == 200


def test_issue_endpoints_require_api_key(client: TestClient, headers):
    response = client.get("/api/v1/issues")
    assert response.status_code == 401

    wrong_headers = {**headers, "X-API-Key": "wrong-key"}
    response = client.get("/api/v1/issues", headers=wrong_headers)
    assert response.status_code == 401

    response = client.get("/api/v1/issues", headers=headers)
    assert response.status_code == 200


def test_create_and_get_issue(client: TestClient, headers):
    response = client.post(
        "/api/v1/issues",
        json={"title": "First issue", "description": "d", "priority": 2},
        headers=headers,
    )
    assert response.status_code == 201
    assert response.json() == {"identifier": "COM-1", "url": None}

    response = client.get("/api/v1/issues/COM-1", headers=headers)
    assert response.status_code == 200
    issue = response.json()
    assert issue["title"] == "First issue"
    assert issue["state"] == "Backlog"
    assert issue["priority"] == 2
    assert issue["identifier"] == "COM-1"

    response = client.get("/api/v1/issues", headers=headers)
    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 1
    assert data["items"][0]["identifier"] == "COM-1"
    assert {
        "identifier",
        "title",
        "description",
        "created_at",
        "started_at",
        "completed_at",
        "state",
        "priority",
        "assignee",
        "parent",
        "url",
        "labels",
    } <= data["items"][0].keys()


def test_list_state_filter_and_pagination(client: TestClient, headers):
    client.post("/api/v1/issues", json={"title": "First"}, headers=headers)
    client.post("/api/v1/issues", json={"title": "Second"}, headers=headers)

    response = client.post(
        "/api/v1/issues/COM-1/state",
        json={"state": "In Progress"},
        headers=headers,
    )
    assert response.status_code == 200

    response = client.get(
        "/api/v1/issues",
        params={"state": "In Progress"},
        headers=headers,
    )
    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 1
    assert len(data["items"]) == 1
    assert data["items"][0]["identifier"] == "COM-1"

    response = client.get(
        "/api/v1/issues",
        params={"limit": 1},
        headers=headers,
    )
    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 2
    assert len(data["items"]) == 1
    assert data["next_cursor"] == "1"


def test_get_unknown_404(client: TestClient, headers):
    response = client.get("/api/v1/issues/COM-999", headers=headers)

    assert response.status_code == 404


def test_update_issue_title(client: TestClient, headers):
    client.post("/api/v1/issues", json={"title": "First"}, headers=headers)

    response = client.patch(
        "/api/v1/issues/COM-1",
        json={"title": "Renamed"},
        headers=headers,
    )
    assert response.status_code == 200
    assert response.json()["title"] == "Renamed"


def test_update_state(client: TestClient, headers):
    client.post("/api/v1/issues", json={"title": "First"}, headers=headers)

    response = client.post(
        "/api/v1/issues/COM-1/state",
        json={"state": "In Progress"},
        headers=headers,
    )
    assert response.status_code == 200
    assert response.json()["state"] == "In Progress"

    response = client.post(
        "/api/v1/issues/COM-1/state",
        json={"state": "Nonsense"},
        headers=headers,
    )
    assert response.status_code == 422


def test_update_priority(client: TestClient, headers):
    client.post("/api/v1/issues", json={"title": "First"}, headers=headers)

    response = client.post(
        "/api/v1/issues/COM-1/priority",
        json={"priority": 4},
        headers=headers,
    )
    assert response.status_code == 200
    assert response.json()["priority"] == 4

    response = client.post(
        "/api/v1/issues/COM-1/priority",
        json={"priority": 9},
        headers=headers,
    )
    assert response.status_code == 422


def test_delete_issue(client: TestClient, headers):
    client.post("/api/v1/issues", json={"title": "First"}, headers=headers)

    response = client.delete("/api/v1/issues/COM-1", headers=headers)
    assert response.status_code == 200
    assert response.json() == {"identifier": "COM-1", "deleted": True}

    response = client.get("/api/v1/issues/COM-1", headers=headers)
    assert response.status_code == 404


def test_history_rows(client: TestClient, headers):
    from config import settings
    from db import get_connection

    client.post("/api/v1/issues", json={"title": "First"}, headers=headers)
    client.post(
        "/api/v1/issues/COM-1/state",
        json={"state": "In Progress"},
        headers=headers,
    )
    client.post(
        "/api/v1/issues/COM-1/priority",
        json={"priority": 3},
        headers=headers,
    )
    client.patch(
        "/api/v1/issues/COM-1",
        json={"title": "Renamed"},
        headers=headers,
    )

    conn = get_connection(settings.db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM issue_history WHERE issue_id='COM-1'"
        ).fetchall()
    finally:
        conn.close()

    assert any(row["field"] == "created" for row in rows)
    assert any(
        row["field"] == "state"
        and row["old_value"] == "Backlog"
        and row["new_value"] == "In Progress"
        for row in rows
    )
    assert any(row["field"] == "priority" for row in rows)
    assert any(row["field"] == "title" for row in rows)
    assert all(row["actor"] and row["at"] for row in rows)


def test_concurrent_create_no_dupes(client: TestClient, headers):
    from service import create_issue

    async def create_issues():
        return await asyncio.gather(
            *(
                asyncio.to_thread(create_issue, f"title {i}")
                for i in range(20)
            )
        )

    results = asyncio.run(create_issues())
    identifiers = [result["identifier"] for result in results]
    numbers = sorted(
        int(identifier.removeprefix("COM-")) for identifier in identifiers
    )

    assert len(set(identifiers)) == 20
    assert numbers == list(range(1, 21))


def test_assignee_flow(client: TestClient, headers):
    from config import settings
    from db import get_connection

    conn = get_connection(settings.db_path)
    try:
        conn.execute(
            "INSERT INTO users(id, name, email) VALUES(?, ?, ?)",
            ("alice@example.com", "Alice", "alice@example.com"),
        )
        conn.commit()
    finally:
        conn.close()

    client.post("/api/v1/issues", json={"title": "First"}, headers=headers)

    response = client.post(
        "/api/v1/issues/COM-1/assignee",
        json={"email": "alice@example.com"},
        headers=headers,
    )
    assert response.status_code == 200
    assert response.json()["assignee"] == "Alice"

    response = client.get(
        "/api/v1/users/by-email",
        params={"email": "alice@example.com"},
        headers=headers,
    )
    assert response.status_code == 200
    assert response.json() == {
        "id": "alice@example.com",
        "name": "Alice",
        "email": "alice@example.com",
    }

    response = client.post(
        "/api/v1/issues/COM-1/assignee",
        json={"email": "unknown@example.com"},
        headers=headers,
    )
    assert response.status_code == 404
