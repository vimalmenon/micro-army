"""Integration tests for governance audit log hooks (COM-1003).

Verifies that priority/state/parent mutations trigger audit writes via the
API endpoints, and that audit write failures are fail-soft (mutation still
succeeds).
"""

import logging
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient


def _create(sqlite_client: TestClient, headers: dict, title: str, **fields):
    return sqlite_client.post(
        "/api/v1/issues",
        json={"title": title, "labels": ["profile:admin"], **fields},
        headers=headers,
    )


def test_priority_change_writes_audit_entry(sqlite_client: TestClient, headers):
    """Audit entry is persisted when priority changes via API."""
    resp = _create(sqlite_client, headers, "Audit test", priority=3)
    assert resp.status_code == 201

    with patch("governance_audit.write_audit_entry", return_value=True) as mock_write:
        resp = sqlite_client.post(
            "/api/v1/issues/COM-1/priority",
            json={"priority": 1},
            headers=headers,
        )
    assert resp.status_code == 200
    assert resp.json()["priority"] == 1
    mock_write.assert_called_once()
    call_kwargs = mock_write.call_args.kwargs
    assert call_kwargs["story_id"] == "COM-1"
    assert call_kwargs["field"] == "priority"
    assert call_kwargs["old_value"] == "3"
    assert call_kwargs["new_value"] == "1"


def test_state_change_writes_audit_entry(sqlite_client: TestClient, headers):
    """Audit entry is persisted when state changes via API."""
    resp = _create(sqlite_client, headers, "State audit test")
    assert resp.status_code == 201

    with patch("governance_audit.write_audit_entry", return_value=True) as mock_write:
        resp = sqlite_client.post(
            "/api/v1/issues/COM-1/state",
            json={"state": "In Progress"},
            headers=headers,
        )
    assert resp.status_code == 200
    assert resp.json()["state"] == "In Progress"
    mock_write.assert_called_once()
    call_kwargs = mock_write.call_args.kwargs
    assert call_kwargs["story_id"] == "COM-1"
    assert call_kwargs["field"] == "state"
    assert call_kwargs["old_value"] == "Backlog"
    assert call_kwargs["new_value"] == "In Progress"


def test_audit_write_failure_does_not_rollback_mutation(
    sqlite_client: TestClient, headers, caplog
):
    """When audit write fails, the mutation still succeeds (fail-soft)."""
    resp = _create(sqlite_client, headers, "Fail-soft test", priority=2)
    assert resp.status_code == 201

    with patch(
        "governance_audit.write_audit_entry",
        side_effect=Exception("KV unavailable"),
    ):
        with caplog.at_level(logging.ERROR):
            resp = sqlite_client.post(
                "/api/v1/issues/COM-1/priority",
                json={"priority": 0},
                headers=headers,
            )

    # Mutation succeeded despite audit failure
    assert resp.status_code == 200
    assert resp.json()["priority"] == 0


def test_audit_endpoint_returns_entries(sqlite_client: TestClient, headers):
    """GET /api/v1/issues/{identifier}/audit returns entries."""
    resp = _create(sqlite_client, headers, "Audit read test")
    assert resp.status_code == 201

    with patch("main.query_items", new_callable=AsyncMock) as mock_query:
        mock_query.return_value = [
            {
                "app": "governance-audit",
                "id": "COM-1#priority#2026-12-24T10:00:00",
                "story_id": "COM-1",
                "field": "priority",
                "old_value": "2",
                "new_value": "1",
                "actor": "elara",
                "source": "api",
                "created_at": "2026-12-24T10:00:00",
            }
        ]
        resp = sqlite_client.get("/api/v1/issues/COM-1/audit", headers=headers)

    assert resp.status_code == 200
    body = resp.json()
    assert "items" in body
    assert body["total"] == 1
    assert body["items"][0]["story_id"] == "COM-1"
    assert body["items"][0]["field"] == "priority"


def test_audit_endpoint_empty_result(sqlite_client: TestClient, headers):
    """GET /api/v1/issues/{identifier}/audit returns empty list when no entries."""
    resp = _create(sqlite_client, headers, "Empty audit test")
    assert resp.status_code == 201

    with patch("main.query_items", new_callable=AsyncMock) as mock_query:
        mock_query.return_value = []
        resp = sqlite_client.get("/api/v1/issues/COM-1/audit", headers=headers)

    assert resp.status_code == 200
    body = resp.json()
    assert body["items"] == []
    assert body["total"] == 0


def test_audit_endpoint_filter_by_actor(sqlite_client: TestClient, headers):
    """GET /api/v1/issues/{identifier}/audit?actor= filters correctly."""
    resp = _create(sqlite_client, headers, "Actor filter test")
    assert resp.status_code == 201

    with patch("main.query_items", new_callable=AsyncMock) as mock_query:
        mock_query.return_value = [
            {
                "id": "COM-1#priority#2026-12-24T10:00:00",
                "story_id": "COM-1",
                "field": "priority",
                "actor": "alice@example.com",
                "source": "api",
                "created_at": "2026-12-24T10:00:00",
            },
            {
                "id": "COM-1#state#2026-12-24T09:00:00",
                "story_id": "COM-1",
                "field": "state",
                "actor": "bob@example.com",
                "source": "ui",
                "created_at": "2026-12-24T09:00:00",
            },
        ]
        resp = sqlite_client.get(
            "/api/v1/issues/COM-1/audit?actor=alice@example.com",
            headers=headers,
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 1
    assert body["items"][0]["actor"] == "alice@example.com"


def test_audit_endpoint_newest_first_ordering(sqlite_client: TestClient, headers):
    """GET /api/v1/issues/{identifier}/audit returns entries newest-first."""
    resp = _create(sqlite_client, headers, "Ordering test")
    assert resp.status_code == 201

    with patch("main.query_items", new_callable=AsyncMock) as mock_query:
        mock_query.return_value = [
            {
                "id": "COM-1#priority#2026-12-24T08:00:00",
                "story_id": "COM-1",
                "field": "priority",
                "actor": "elara",
                "source": "api",
                "created_at": "2026-12-24T08:00:00",
            },
            {
                "id": "COM-1#state#2026-12-24T10:00:00",
                "story_id": "COM-1",
                "field": "state",
                "actor": "elara",
                "source": "api",
                "created_at": "2026-12-24T10:00:00",
            },
            {
                "id": "COM-1#parent#2026-12-24T09:00:00",
                "story_id": "COM-1",
                "field": "parent",
                "actor": "elara",
                "source": "api",
                "created_at": "2026-12-24T09:00:00",
            },
        ]
        resp = sqlite_client.get("/api/v1/issues/COM-1/audit", headers=headers)

    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 3
    # Newest first
    assert body["items"][0]["created_at"] == "2026-12-24T10:00:00"
    assert body["items"][1]["created_at"] == "2026-12-24T09:00:00"
    assert body["items"][2]["created_at"] == "2026-12-24T08:00:00"


def test_audit_endpoint_limit_parameter(sqlite_client: TestClient, headers):
    """GET /api/v1/issues/{identifier}/audit?limit=N respects the limit."""
    resp = _create(sqlite_client, headers, "Limit test")
    assert resp.status_code == 201

    with patch("main.query_items", new_callable=AsyncMock) as mock_query:
        mock_query.return_value = [
            {
                "id": f"COM-1#field{i}#2026-12-24T{10 + i:02d}:00:00",
                "story_id": "COM-1",
                "field": f"field{i}",
                "actor": "elara",
                "source": "api",
                "created_at": f"2026-12-24T{10 + i:02d}:00:00",
            }
            for i in range(10)
        ]
        resp = sqlite_client.get(
            "/api/v1/issues/COM-1/audit?limit=3", headers=headers
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 3
