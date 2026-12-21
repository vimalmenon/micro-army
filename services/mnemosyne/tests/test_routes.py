import asyncio
from contextlib import closing
from datetime import datetime
from unittest.mock import AsyncMock, patch

import main as main_module
import pytest
from db import get_connection
from fastapi.testclient import TestClient
from main import app

from services.hestia.scripts.unblock_apollo_blocked_children import get_activity


def _create_issue(client: TestClient, headers, title, **fields):
    return client.post(
        "/api/v1/issues",
        json={"title": title, "labels": ["profile:admin"], **fields},
        headers=headers,
    )


def test_health(sqlite_client: TestClient):
    response = sqlite_client.get("/health")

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


def test_livez(client: TestClient, monkeypatch):
    def fail_get_connection():
        raise AssertionError("/livez must not open SQLite")

    monkeypatch.setattr(main_module, "get_connection", fail_get_connection)
    response = client.get("/livez")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readyz(client: TestClient, monkeypatch):
    def fail_table_counts(conn):
        raise AssertionError("/readyz must not scan table counts")

    monkeypatch.setattr(main_module, "table_counts", fail_table_counts)
    response = client.get("/readyz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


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
    response = _create_issue(client, headers, "First issue", description="d", priority=2)
    assert response.status_code == 201
    assert response.json() == {
        "identifier": "COM-1",
        "url": None,
        "created_by": "elara",
    }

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
        "created_by",
        "started_at",
        "completed_at",
        "state",
        "priority",
        "assignee",
        "parent",
        "url",
        "labels",
    } <= data["items"][0].keys()


def test_list_issues_response_has_items_with_grooming_timestamp_keys(
    client: TestClient, headers
):
    for title in ("Groomed issue", "Untouched issue"):
        response = _create_issue(client, headers, title)
        assert response.status_code == 201

    for state in ("Grooming", "In Progress"):
        response = client.post(
            "/api/v1/issues/COM-1/state", json={"state": state}, headers=headers
        )
        assert response.status_code == 200

    response = client.get("/api/v1/issues", headers=headers)
    assert response.status_code == 200
    body = response.json()
    assert isinstance(body["items"], list)
    assert len(body["items"]) == 2
    for item in body["items"]:
        assert "grooming_started_at" in item and "grooming_completed_at" in item

    issues = {item["identifier"]: item for item in body["items"]}
    started_at = issues["COM-1"]["grooming_started_at"]
    completed_at = issues["COM-1"]["grooming_completed_at"]
    assert isinstance(started_at, str) and started_at
    assert isinstance(completed_at, str) and completed_at
    assert datetime.fromisoformat(started_at) <= datetime.fromisoformat(completed_at)
    assert issues["COM-2"]["grooming_started_at"] is None
    assert issues["COM-2"]["grooming_completed_at"] is None


def test_list_issues_handler_returns_wrapper_with_grooming_fields():
    untouched_issue = {
        "identifier": "COM-2",
        "title": "Untouched issue",
        "description": "",
        "state": "Backlog",
        "priority": None,
        "parent": None,
        "url": None,
        "assignee": None,
        "created_at": "2026-12-18T09:00:00+00:00",
        "started_at": None,
        "completed_at": None,
    }
    timestamps = {
        "grooming_started_at": "2026-12-18T09:15:00+00:00",
        "grooming_completed_at": "2026-12-18T09:30:00+00:00",
    }
    groomed_issue = {
        **untouched_issue,
        "identifier": "COM-1",
        "title": "Groomed issue",
        "state": "In Progress",
        "started_at": timestamps["grooming_completed_at"],
        **timestamps,
    }
    payload = {
        "items": [groomed_issue, untouched_issue],
        "total": 2,
        "next_cursor": None,
    }

    with patch.object(main_module.service, "list_issues") as patched:
        patched.return_value = payload
        result = main_module.list_issues(state=None, limit=50, offset=0)

    patched.assert_called_once_with(None, 50, 0)
    assert isinstance(result.items, list)
    assert len(result.items) == 2
    groomed, untouched = result.model_dump()["items"]
    for item in (groomed, untouched):
        assert timestamps.keys() <= item.keys()
    assert {key: groomed[key] for key in timestamps} == timestamps
    assert untouched["grooming_started_at"] is None
    assert untouched["grooming_completed_at"] is None


@pytest.mark.parametrize(("limit", "status"), [(1000, 200), (10000, 200), (10001, 422)])
def test_list_issues_validates_large_page_limits(
    client: TestClient, headers, limit, status
):
    payload = {"items": [], "total": 0, "next_cursor": None}
    with patch.object(
        main_module.service, "list_issues", return_value=payload
    ) as listing:
        response = client.get(
            "/api/v1/issues", params={"limit": limit}, headers=headers
        )

    assert response.status_code == status
    if status == 200:
        listing.assert_called_once_with(None, limit, 0)
        assert response.json() == payload
    else:
        listing.assert_not_called()


def test_list_issues_compact_serializes_only_present_fields(
    client: TestClient, headers
):
    item = {
        "identifier": "COM-1",
        "title": "Epic",
        "state": "Grooming",
        "parent": None,
        "labels": ["profile:admin"],
        "created_at": "2026-12-18T09:15:00+00:00",
    }
    payload = {"items": [item], "total": 1, "next_cursor": None}
    with patch.object(
        main_module.service, "list_issues", return_value=payload
    ) as listing:
        response = client.get(
            "/api/v1/issues",
            params={"compact": "true", "limit": 10000},
            headers=headers,
        )

    assert response.status_code == 200
    listing.assert_called_once_with(None, 10000, 0, compact=True)
    assert response.json() == payload


def test_sqlite_compact_list_leaves_full_fields_available(sqlite_client, headers):
    _create_issue(sqlite_client, headers, "Story", description="Full details")
    full = sqlite_client.get("/api/v1/issues", headers=headers)
    compact = sqlite_client.get("/api/v1/issues?compact=true", headers=headers)

    assert full.status_code == compact.status_code == 200
    full_item = full.json()["items"][0]
    item = compact.json()["items"][0]
    assert item["identifier"] == full_item["identifier"]
    assert item["labels"] == full_item["labels"] == ["profile:admin"]
    assert item["grooming_started_at"] is full_item["grooming_started_at"] is None
    assert full_item["description"] == "Full details"
    assert "description" not in item
    qa_defaults = {
        "qa_verdict": None,
        "qa_reviewer": None,
        "qa_reviewed_at": None,
        "qa_evidence": [],
        "qa_findings": "",
    }
    assert {field: item[field] for field in qa_defaults} == qa_defaults
    assert {field: full_item[field] for field in qa_defaults} == qa_defaults


def test_list_state_filter_and_pagination(client: TestClient, headers):
    _create_issue(client, headers, "First")
    _create_issue(client, headers, "Second")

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
    cursor = data["next_cursor"]
    assert isinstance(cursor, str) and cursor
    remaining = {"COM-1", "COM-2"} - {data["items"][0]["identifier"]}
    assert len(remaining) == 1

    response = client.get(
        "/api/v1/issues", params={"limit": 1, "cursor": cursor}, headers=headers
    )
    assert response.status_code == 200
    data = response.json()
    assert [item["identifier"] for item in data["items"]] == list(remaining)
    assert data["next_cursor"] is None


def test_get_unknown_404(client: TestClient, headers):
    response = client.get("/api/v1/issues/COM-999", headers=headers)

    assert response.status_code == 404


def test_update_issue_title(client: TestClient, headers):
    _create_issue(client, headers, "First")

    response = client.patch(
        "/api/v1/issues/COM-1",
        json={"title": "Renamed"},
        headers=headers,
    )
    assert response.status_code == 200
    assert response.json()["title"] == "Renamed"


def test_update_issue_sets_and_changes_parent(sqlite_client: TestClient, headers):
    for title in ("First parent", "Second parent", "Story"):
        response = _create_issue(sqlite_client, headers, title, description="Details", priority=2)
        assert response.status_code == 201

    path = "/api/v1/issues/COM-3"
    original = sqlite_client.get(path, headers=headers).json()
    assert original["title"] == "Story"
    assert original["state"] == "Backlog"
    assert original["parent"] is None

    for parent in ("COM-1", "COM-2"):
        response = sqlite_client.patch(path, json={"parent": parent}, headers=headers)
        assert response.status_code == 200
        assert response.json() == {**original, "parent": parent}
        persisted = sqlite_client.get(path, headers=headers)
        assert persisted.status_code == 200
        assert persisted.json() == response.json()


@pytest.mark.parametrize(
    "parent, status, detail",
    [
        ("COM-1", 422, "issue cannot be its own parent"),
        ("COM-999", 404, "parent issue COM-999 not found"),
    ],
)
def test_update_issue_rejects_invalid_parent(
    client: TestClient, headers, parent, status, detail
):
    created = _create_issue(client, headers, "Story")
    assert created.status_code == 201
    path = "/api/v1/issues/COM-1"

    response = client.patch(path, json={"parent": parent}, headers=headers)
    assert response.status_code == status
    assert response.json()["detail"] == detail
    assert client.get(path, headers=headers).json()["parent"] is None


def test_update_issue_normalizes_parent_and_records_changes(
    sqlite_client: TestClient, headers
):
    from config import settings

    for title in ("Parent", "Story"):
        response = _create_issue(sqlite_client, headers, title)
        assert response.status_code == 201

    path = "/api/v1/issues/COM-2"
    for body, expected in (
        ({"parent": " COM-1 "}, "COM-1"),
        ({"parent": "COM-1"}, "COM-1"),
        ({"title": "Renamed"}, "COM-1"),
        ({"parent": None}, "COM-1"),
        ({"parent": "   "}, None),
    ):
        response = sqlite_client.patch(path, json=body, headers=headers)
        assert response.status_code == 200
        assert response.json()["parent"] == expected

    with closing(get_connection(settings.db_path)) as conn:
        rows = conn.execute(
            "SELECT old_value, new_value, actor FROM issue_history "
            "WHERE issue_id='COM-2' AND field='parent' ORDER BY rowid"
        ).fetchall()

    assert [tuple(row) for row in rows] == [
        (None, "COM-1", "elara"),
        ("COM-1", None, "elara"),
    ]


def test_update_state(client: TestClient, headers):
    _create_issue(client, headers, "First")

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
    assert response.status_code == 400


def test_update_state_accepts_grooming(client: TestClient, headers):
    _create_issue(client, headers, "First")

    response = client.post(
        "/api/v1/issues/COM-1/state",
        json={"state": "Grooming"},
        headers=headers,
    )
    assert response.status_code == 200
    assert response.json()["state"] == "Grooming"


def test_update_state_with_matching_expected_state(client: TestClient, headers):
    _create_issue(client, headers, "First")
    path = "/api/v1/issues/COM-1/state"
    assert (
        client.post(path, json={"state": "Blocked"}, headers=headers).status_code == 200
    )

    response = client.post(
        path, json={"state": "Todo", "expected_state": "Blocked"}, headers=headers
    )
    assert response.status_code == 200
    assert response.json()["state"] == "Todo"


def test_update_priority(client: TestClient, headers):
    _create_issue(client, headers, "First")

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
    _create_issue(client, headers, "First")

    response = client.delete("/api/v1/issues/COM-1", headers=headers)
    assert response.status_code == 200
    assert response.json() == {"identifier": "COM-1", "deleted": True}

    response = client.get("/api/v1/issues/COM-1", headers=headers)
    assert response.status_code == 404


def test_history_rows(sqlite_client: TestClient, headers):
    from config import settings
    from db import get_connection

    _create_issue(sqlite_client, headers, "First")
    sqlite_client.post(
        "/api/v1/issues/COM-1/state",
        json={"state": "In Progress"},
        headers=headers,
    )
    sqlite_client.post(
        "/api/v1/issues/COM-1/priority",
        json={"priority": 3},
        headers=headers,
    )
    sqlite_client.patch(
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


def test_concurrent_create_no_dupes(sqlite_client: TestClient, headers):
    from service import create_issue

    async def create_issues():
        return await asyncio.gather(
            *(asyncio.to_thread(create_issue, f"title {i}") for i in range(20))
        )

    results = asyncio.run(create_issues())
    identifiers = [result["identifier"] for result in results]
    numbers = sorted(int(identifier.removeprefix("COM-")) for identifier in identifiers)

    assert len(set(identifiers)) == 20
    assert numbers == list(range(1, 21))


def test_assignee_flow(sqlite_client: TestClient, headers):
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

    _create_issue(sqlite_client, headers, "First")

    response = sqlite_client.post(
        "/api/v1/issues/COM-1/assignee",
        json={"email": "alice@example.com"},
        headers=headers,
    )
    assert response.status_code == 200
    assert response.json()["assignee"] == "Alice"

    response = sqlite_client.get(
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

    response = sqlite_client.post(
        "/api/v1/issues/COM-1/assignee",
        json={"email": "unknown@example.com"},
        headers=headers,
    )
    assert response.status_code == 404


def test_import_issue_full_fidelity(sqlite_client: TestClient, headers):
    from config import settings
    from db import get_connection

    comment = {
        "author": "Bob",
        "body": "Verified",
        "created_at": "2025-01-03T10:00:00Z",
    }
    issue = {
        "identifier": "COM-99",
        "title": "Imported issue",
        "description": "Original description",
        "state": "Done",
        "priority": 3,
        "parent_id": "COM-1",
        "url": "https://linear.app/example/issue/COM-99",
        "created_at": "2025-01-01T10:00:00Z",
        "started_at": "2025-01-02T10:00:00Z",
        "completed_at": "2025-01-03T10:00:00Z",
        "assignee": "Alice",
        "linear_id": "uuid-1",
        "labels": ["UI", "infra"],
        "comments": [comment],
    }
    response = sqlite_client.post(
        "/api/v1/issues/import", json={"issues": [issue]}, headers=headers
    )
    assert response.status_code == 200
    assert response.json() == {"imported": 1, "updated": 0, "total": 1}

    response = sqlite_client.get("/api/v1/issues/COM-99", headers=headers)
    assert response.status_code == 200
    body = response.json()
    assert body["title"] == "Imported issue"
    assert body["state"] == "Done"
    assert body["priority"] == 3
    assert body["parent"] == "COM-1"
    assert body["assignee"] == "Alice"
    assert body["labels"] == ["UI", "infra"]
    assert body["created_at"] == "2025-01-01T10:00:00Z"

    conn = get_connection(settings.db_path)
    try:
        row = conn.execute("SELECT linear_id FROM issues WHERE id='COM-99'").fetchone()
        assert row["linear_id"] == "uuid-1"
        row = conn.execute(
            "SELECT * FROM issue_comments WHERE issue_id='COM-99'"
        ).fetchone()
        assert dict(row) == {"id": "COM-99#0", "issue_id": "COM-99", **comment}
    finally:
        conn.close()


def test_import_issues_is_idempotent(sqlite_client: TestClient, headers):
    from config import settings
    from db import get_connection

    payload = {
        "issues": [
            {
                "identifier": "COM-99",
                "title": "Imported issue",
                "labels": ["infra", "UI", "infra"],
                "comments": [{"body": "Still here"}],
            }
        ]
    }
    first = sqlite_client.post("/api/v1/issues/import", json=payload, headers=headers)
    second = sqlite_client.post("/api/v1/issues/import", json=payload, headers=headers)
    assert first.status_code == second.status_code == 200
    assert first.json() == {"imported": 1, "updated": 0, "total": 1}
    assert second.json() == {"imported": 0, "updated": 1, "total": 1}

    conn = get_connection(settings.db_path)
    try:
        comments = conn.execute(
            "SELECT id, body FROM issue_comments WHERE issue_id='COM-99'"
        ).fetchall()
        labels = conn.execute(
            "SELECT label FROM issue_labels WHERE issue_id='COM-99' ORDER BY label"
        ).fetchall()
        assert [tuple(row) for row in comments] == [("COM-99#0", "Still here")]
        assert [row["label"] for row in labels] == ["UI", "infra"]
    finally:
        conn.close()


def test_import_issues_preserves_states(sqlite_client: TestClient, headers):
    states = ["Done", "Canceled", "Duplicate", "Archived", "Custom state"]
    issues = [
        {"identifier": f"COM-{index}", "title": state, "state": state}
        for index, state in enumerate(states, start=1)
    ]
    response = sqlite_client.post(
        "/api/v1/issues/import", json={"issues": issues}, headers=headers
    )
    assert response.status_code == 200
    assert response.json() == {
        "imported": len(issues),
        "updated": 0,
        "total": len(issues),
    }

    for issue in issues:
        response = sqlite_client.get(f"/api/v1/issues/{issue['identifier']}", headers=headers)
        assert response.status_code == 200
        assert response.json()["state"] == issue["state"]


def test_import_issues_advances_sequence(client: TestClient, headers):
    response = client.post(
        "/api/v1/issues/import",
        json={"issues": [{"identifier": "COM-200", "title": "Imported"}]},
        headers=headers,
    )
    assert response.status_code == 200

    response = _create_issue(client, headers, "New issue")
    assert response.status_code == 201
    assert response.json()["identifier"] == "COM-201"


def test_add_comment(sqlite_client: TestClient, headers, monkeypatch):
    import service

    _create_issue(sqlite_client, headers, "First")
    timestamp = "2025-01-03T10:00:00+00:00"
    monkeypatch.setattr(service, "_iso_now", lambda: timestamp)
    headers = {**headers, "X-Actor": "Alice"}
    path = "/api/v1/issues/COM-1/comments"

    response = sqlite_client.post(path, json={"body": "First comment"}, headers=headers)
    assert response.status_code == 200
    assert response.json() == {
        "id": f"COM-1#c{timestamp}",
        "issue_id": "COM-1",
        "author": "Alice",
        "body": "First comment",
        "created_at": timestamp,
    }

    second = sqlite_client.post(
        path, json={"body": "Second comment", "author": "Bob"}, headers=headers
    )
    assert second.status_code == 200
    assert second.json()["id"] != response.json()["id"]
    assert second.json()["author"] == "Bob"
    assert sqlite_client.get("/health").json()["counts"]["comments"] == 2


def test_list_comments_requires_key_and_existing_issue(client: TestClient, headers):
    path = "/api/v1/issues/COM-1/comments"
    assert client.get(path).status_code == 401
    assert client.get(path, headers=headers).status_code == 404

    _create_issue(client, headers, "Empty")
    response = client.get(path, headers=headers)
    assert response.status_code == 200
    activity = client.get("/api/v1/issues/COM-1/activity", headers=headers).json()
    assert response.json() == {
        "items": [],
        "total": 0,
        "revision": activity["revision"],
    }


def test_activity_requires_key_and_existing_issue(client: TestClient, headers):
    path = "/api/v1/issues/COM-1/activity"
    assert client.get(path).status_code == 401
    assert client.get(path, headers=headers).status_code == 404


def test_activity_and_comments_order_by_utc_timestamp_then_id(
    sqlite_client: TestClient, headers, sqlite_db_path
):
    comments = [
        {
            "body": "Subsecond",
            "author": "Alice",
            "created_at": "2025-01-02T09:00:00.500000+00:00",
        },
        {
            "body": "First at timestamp",
            "author": None,
            "created_at": "2025-01-02T09:00:00Z",
        },
        {
            "body": "Second at timestamp",
            "author": "Bob",
            "created_at": "2025-01-02T17:00:00+08:00",
        },
        {"body": "Undated", "author": None, "created_at": None},
        {"body": "Malformed", "author": None, "created_at": "invalid"},
        {"body": "Naive", "author": None, "created_at": "2025-01-02T08:59:59"},
        {
            "body": "Earlier offset",
            "author": None,
            "created_at": "2025-01-02T16:59:58+08:00",
        },
    ]
    imported = sqlite_client.post(
        "/api/v1/issues/import",
        json={
            "issues": [
                {
                    "identifier": "COM-1",
                    "title": "Target",
                    "state": "Blocked",
                    "comments": comments,
                },
                {
                    "identifier": "COM-2",
                    "title": "Other",
                    "comments": [{"body": "Other"}],
                },
            ]
        },
        headers=headers,
    )
    assert imported.status_code == 200
    history = [
        {
            "id": f"h{i}",
            "issue_id": "COM-1",
            "field": "state",
            "old_value": "Todo",
            "new_value": "Blocked",
            "actor": "elara",
            "at": comment["created_at"],
        }
        for i, comment in enumerate(comments)
    ]
    with closing(get_connection(sqlite_db_path)) as db:
        with db:
            db.executemany(
                "INSERT INTO issue_history (id, issue_id, field, old_value, new_value, actor, at) "
                "VALUES (:id, :issue_id, :field, :old_value, :new_value, :actor, :at)",
                history,
            )
        snapshot = sqlite_client.get("/api/v1/issues/COM-1/activity", headers=headers)
        assert snapshot.status_code == 200
        activity = snapshot.json()
        assert get_activity("", {}, "COM-1", db) == activity

    order = (6, 5, 1, 2, 0, 3, 4)
    assert activity == {
        "state": "Blocked",
        "comments": [
            {"id": f"COM-1#{i}", "issue_id": "COM-1", **comments[i]} for i in order
        ],
        "history": [history[i] for i in order],
        "revision": activity["revision"],
    }
    assert len(activity["revision"]) == 64
    response = sqlite_client.get("/api/v1/issues/COM-1/comments", headers=headers)
    assert response.status_code == 200
    assert response.json() == {
        "items": activity["comments"],
        "total": len(comments),
        "revision": activity["revision"],
    }


def test_label_flow(sqlite_client: TestClient, headers):
    from config import settings
    from db import get_connection

    _create_issue(sqlite_client, headers, "First")
    headers = {**headers, "X-Actor": "Alice"}
    path = "/api/v1/issues/COM-1/labels"
    label = "agent:macbook"

    for _ in range(2):
        response = sqlite_client.post(path, json={"label": label}, headers=headers)
        assert response.status_code == 200
        assert response.json()["labels"] == [label, "profile:admin"]

    for _ in range(2):
        response = sqlite_client.delete(f"{path}/{label}", headers=headers)
        assert response.status_code == 200
        assert response.json()["labels"] == ["profile:admin"]

    conn = get_connection(settings.db_path)
    try:
        rows = conn.execute(
            "SELECT old_value, new_value, actor FROM issue_history "
            "WHERE issue_id='COM-1' AND field='label' ORDER BY rowid"
        ).fetchall()
    finally:
        conn.close()

    assert [tuple(row) for row in rows] == [
        (None, label, "Alice"),
        (label, None, "Alice"),
    ]


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "comments", {"body": "Comment"}),
        ("POST", "labels", {"label": "agent:macbook"}),
        ("DELETE", "labels/agent:macbook", None),
    ],
)
def test_comment_and_label_writes_on_unknown_issue(
    client: TestClient, headers, method, path, body
):
    response = client.request(
        method, f"/api/v1/issues/COM-999/{path}", json=body, headers=headers
    )
    assert response.status_code == 404
    assert response.json() == {"detail": "issue COM-999 not found"}
