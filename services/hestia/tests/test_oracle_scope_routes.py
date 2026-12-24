"""Route tests for Oracle scope management API (COM-821)."""

from unittest.mock import AsyncMock, patch

import pytest


def test_get_current_scope(client, admin_headers):
    """GET /api/v1/oracle/scope returns the current scope."""
    scope = {
        "version": 5,
        "scope_text": "Test scope",
        "in_scope": ["feature-a", "feature-b"],
        "out_of_scope": ["feature-c"],
        "updated_by": "admin",
        "updated_at": "2026-12-24T10:00:00+00:00",
    }
    with patch("src.main.get_scope", AsyncMock(return_value=scope)):
        response = client.get("/api/v1/oracle/scope", headers=admin_headers)
    assert response.status_code == 200
    data = response.json()
    assert data["version"] == 5
    assert data["scope_text"] == "Test scope"
    assert data["in_scope"] == ["feature-a", "feature-b"]
    assert data["out_of_scope"] == ["feature-c"]


def test_get_current_scope_profile_query(client, admin_headers):
    """GET /api/v1/oracle/scope?profile=admin returns scope for that profile."""
    scope = {
        "version": 1,
        "scope_text": "Admin scope",
        "in_scope": [],
        "out_of_scope": [],
    }
    with patch("src.main.get_scope", AsyncMock(return_value=scope)) as mock_get:
        response = client.get(
            "/api/v1/oracle/scope?profile=admin", headers=admin_headers
        )
    assert response.status_code == 200
    mock_get.assert_awaited_once_with("admin")


def test_update_scope_full_replacement(client, admin_headers):
    """PUT /api/v1/oracle/scope replaces the scope and bumps version."""
    request = {
        "scope_text": "New scope",
        "in_scope": ["new-feature"],
        "out_of_scope": ["old-feature"],
        "expected_version": 5,
    }
    result = {
        "version": 6,
        "scope_text": "New scope",
        "in_scope": ["new-feature"],
        "out_of_scope": ["old-feature"],
        "updated_by": "admin",
        "updated_at": "2026-12-24T11:00:00+00:00",
    }
    with patch("src.main.set_scope", AsyncMock(return_value=result)) as mock_set:
        response = client.put(
            "/api/v1/oracle/scope", json=request, headers=admin_headers
        )
    assert response.status_code == 200
    data = response.json()
    assert data["version"] == 6
    assert data["scope_text"] == "New scope"
    mock_set.assert_awaited_once()
    call_args = mock_set.await_args
    assert call_args.args == ("New scope", ["new-feature"], ["old-feature"])
    assert call_args.kwargs["expected_version"] == 5
    assert call_args.kwargs["profile"] is None


def test_update_scope_version_conflict(client, admin_headers):
    """PUT /api/v1/oracle/scope returns 409 on version conflict."""
    from oracle_scope import ScopeVersionConflict

    request = {
        "scope_text": "New scope",
        "in_scope": [],
        "out_of_scope": [],
        "expected_version": 5,
    }
    with patch("src.main.set_scope", AsyncMock(side_effect=ScopeVersionConflict(5, 6))):
        response = client.put(
            "/api/v1/oracle/scope", json=request, headers=admin_headers
        )
    assert response.status_code == 409
    assert "version" in response.json()["detail"].lower()


def test_patch_scope_partial_update(client, admin_headers):
    """PATCH /api/v1/oracle/scope partially updates the scope."""
    request = {
        "scope_text": "Updated text",
        "expected_version": 5,
    }
    result = {
        "version": 6,
        "scope_text": "Updated text",
        "in_scope": ["existing"],
        "out_of_scope": [],
        "updated_by": "admin",
        "updated_at": "2026-12-24T11:00:00+00:00",
    }
    with patch("src.main.patch_scope", AsyncMock(return_value=result)) as mock_patch:
        response = client.patch(
            "/api/v1/oracle/scope", json=request, headers=admin_headers
        )
    assert response.status_code == 200
    data = response.json()
    assert data["version"] == 6
    assert data["scope_text"] == "Updated text"
    mock_patch.assert_awaited_once()


def test_list_scope_versions(client, admin_headers):
    """GET /api/v1/oracle/scope/versions returns version history."""
    versions = [
        {"version": 1, "scope_text": "v1", "in_scope": [], "out_of_scope": []},
        {"version": 2, "scope_text": "v2", "in_scope": [], "out_of_scope": []},
    ]
    with patch("src.main.list_versions", AsyncMock(return_value=versions)):
        response = client.get("/api/v1/oracle/scope/versions", headers=admin_headers)
    assert response.status_code == 200
    data = response.json()
    assert len(data["items"]) == 2
    assert data["items"][0]["version"] == 1
    assert data["items"][1]["version"] == 2


def test_get_scope_version(client, admin_headers):
    """GET /api/v1/oracle/scope/versions/{version} returns a specific version."""
    version = {
        "version": 3,
        "scope_text": "Version 3",
        "in_scope": ["feature-x"],
        "out_of_scope": [],
    }
    with patch("src.main.get_version", AsyncMock(return_value=version)):
        response = client.get("/api/v1/oracle/scope/versions/3", headers=admin_headers)
    assert response.status_code == 200
    data = response.json()
    assert data["version"] == 3
    assert data["scope_text"] == "Version 3"


def test_get_scope_version_not_found(client, admin_headers):
    """GET /api/v1/oracle/scope/versions/{version} returns 404 when missing."""
    with patch("src.main.get_version", AsyncMock(return_value=None)):
        response = client.get(
            "/api/v1/oracle/scope/versions/999", headers=admin_headers
        )
    assert response.status_code == 404
    assert "not found" in response.json()["detail"]


def test_get_scope_audit_trail(client, admin_headers):
    """GET /api/v1/oracle/scope/audit returns audit events."""
    events = [
        {
            "id": "evt-1",
            "version": 5,
            "action": "update",
            "updated_by": "admin",
            "updated_at": "2026-12-24T10:00:00+00:00",
            "reason": "Added feature-x",
        },
        {
            "id": "evt-2",
            "version": 4,
            "action": "rollback",
            "updated_by": "admin",
            "updated_at": "2026-12-23T10:00:00+00:00",
            "reason": "Reverted bad change",
        },
    ]
    with patch("src.main.list_audit_events", AsyncMock(return_value=events)):
        response = client.get("/api/v1/oracle/scope/audit", headers=admin_headers)
    assert response.status_code == 200
    data = response.json()
    assert len(data["items"]) == 2
    assert data["items"][0]["action"] == "update"
    assert data["items"][1]["action"] == "rollback"


def test_get_scope_audit_with_limit(client, admin_headers):
    """GET /api/v1/oracle/scope/audit?limit=10 respects limit parameter."""
    with patch("src.main.list_audit_events", AsyncMock(return_value=[])) as mock_list:
        response = client.get(
            "/api/v1/oracle/scope/audit?limit=10", headers=admin_headers
        )
    assert response.status_code == 200
    mock_list.assert_awaited_once_with(10)


def test_rollback_scope(client, admin_headers):
    """POST /api/v1/oracle/scope/rollback rolls back to a previous version."""
    request = {
        "version": 3,
        "updated_by": "admin",
        "reason": "Reverting bad change",
    }
    result = {
        "version": 6,
        "scope_text": "Version 3 content",
        "in_scope": [],
        "out_of_scope": [],
        "updated_by": "admin",
        "updated_at": "2026-12-24T12:00:00+00:00",
    }
    with patch(
        "src.main.rollback_scope", AsyncMock(return_value=result)
    ) as mock_rollback:
        response = client.post(
            "/api/v1/oracle/scope/rollback", json=request, headers=admin_headers
        )
    assert response.status_code == 200
    data = response.json()
    assert data["version"] == 6
    mock_rollback.assert_awaited_once_with(
        3, "admin", "Reverting bad change", profile=None
    )


def test_rollback_scope_version_not_found(client, admin_headers):
    """POST /api/v1/oracle/scope/rollback returns 404 when version missing."""
    request = {"version": 999, "updated_by": "admin", "reason": "test"}
    with patch(
        "src.main.rollback_scope",
        AsyncMock(side_effect=ValueError("version 999 not found")),
    ):
        response = client.post(
            "/api/v1/oracle/scope/rollback", json=request, headers=admin_headers
        )
    assert response.status_code == 404
    assert "not found" in response.json()["detail"]


def test_diff_scope_versions(client, admin_headers):
    """GET /api/v1/oracle/scope/diff?a=3&b=5 returns diff between versions."""
    diff = {
        "from": 3,
        "to": 5,
        "scope_text": {"changed": True, "unified": "--- v3\n+++ v5\n@@ ..."},
        "in_scope": {"added": ["new-feature"], "removed": []},
        "out_of_scope": {"added": [], "removed": ["old-feature"]},
    }
    with patch("src.main.diff_versions", AsyncMock(return_value=diff)):
        response = client.get(
            "/api/v1/oracle/scope/diff?a=3&b=5", headers=admin_headers
        )
    assert response.status_code == 200
    data = response.json()
    assert data["from"] == 3
    assert data["to"] == 5
    assert data["scope_text_changed"] is True
    assert "new-feature" in data["in_scope_added"]


def test_scope_routes_require_auth(client, _cognito_configured):
    """Scope management routes require authentication."""
    routes = [
        ("GET", "/api/v1/oracle/scope"),
        ("GET", "/api/v1/oracle/scope/versions"),
        ("GET", "/api/v1/oracle/scope/versions/1"),
        ("GET", "/api/v1/oracle/scope/audit"),
        ("GET", "/api/v1/oracle/scope/diff?a=1&b=2"),
        ("PUT", "/api/v1/oracle/scope"),
        ("PATCH", "/api/v1/oracle/scope"),
        ("POST", "/api/v1/oracle/scope/rollback"),
    ]
    for method, path in routes:
        if method == "GET":
            response = client.get(path)
        elif method == "PUT":
            response = client.put(path, json={})
        elif method == "PATCH":
            response = client.patch(path, json={})
        elif method == "POST":
            response = client.post(path, json={})
        assert response.status_code in (
            401,
            403,
        ), f"{method} {path} should require auth"


def test_scope_routes_accept_profile_query(client, admin_headers):
    """Scope routes accept profile query parameter."""
    with patch("src.main.get_scope", AsyncMock(return_value={"version": 1})) as mock:
        client.get("/api/v1/oracle/scope?profile=admin", headers=admin_headers)
        mock.assert_awaited_once_with("admin")

    with patch("src.main.list_versions", AsyncMock(return_value=[])) as mock:
        client.get(
            "/api/v1/oracle/scope/versions?profile=completeautomate",
            headers=admin_headers,
        )
        mock.assert_awaited_once_with("completeautomate")
