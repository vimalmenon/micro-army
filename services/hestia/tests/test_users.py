import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, call, patch

import pytest
from fastapi import HTTPException

import admin_routes
from sophia_models import CreateUserRequest


def _cognito_user():
    created = datetime(2026, 1, 2, tzinfo=timezone.utc)
    modified = datetime(2026, 1, 3, tzinfo=timezone.utc)
    return {
        "Username": "alice",
        "Attributes": [{"Name": "email", "Value": "alice@example.com"}],
        "UserStatus": "CONFIRMED",
        "Enabled": True,
        "UserCreateDate": created,
        "UserLastModifiedDate": modified,
    }


def test_list_users_success_with_asyncmock():
    upstream = AsyncMock(return_value={"Users": [_cognito_user()]})

    with patch.object(admin_routes, "list_users", new=upstream):
        result = asyncio.run(admin_routes.get_users())

    upstream.assert_awaited_once_with()
    assert result.total == 1
    item = result.items[0]
    assert item.username == "alice"
    assert item.email == "alice@example.com"
    assert item.status == "CONFIRMED"
    assert item.enabled is True
    assert item.created_at == "2026-01-02T00:00:00+00:00"
    assert item.last_modified_at == "2026-01-03T00:00:00+00:00"


def test_list_users_empty_success_with_asyncmock():
    upstream = AsyncMock(return_value={"Users": []})

    with patch.object(admin_routes, "list_users", new=upstream):
        result = asyncio.run(admin_routes.get_users())

    upstream.assert_awaited_once_with()
    assert result.total == 0
    assert result.items == []


def test_create_user_success_assigns_groups_with_asyncmock():
    create = AsyncMock(
        return_value={
            "User": {
                "Username": "cognito-bob",
                "Attributes": [{"Name": "email", "Value": "bob@example.com"}],
                "UserStatus": "FORCE_CHANGE_PASSWORD",
                "Enabled": True,
            }
        }
    )
    add_group = AsyncMock(return_value={})
    body = CreateUserRequest(
        email="bob@example.com",
        temporary_password="Temp-123!",
        groups=["Admin", "operators"],
        message_action="RESEND",
    )

    with (
        patch.object(admin_routes, "create_user", new=create),
        patch.object(admin_routes, "add_user_to_group", new=add_group),
    ):
        result = asyncio.run(admin_routes.post_user(body))

    create.assert_awaited_once_with("bob@example.com", "Temp-123!", "RESEND")
    assert add_group.await_args_list == [
        call("cognito-bob", "Admin"),
        call("cognito-bob", "operators"),
    ]
    assert result.username == "cognito-bob"
    assert result.email == "bob@example.com"
    assert result.status == "FORCE_CHANGE_PASSWORD"
    assert result.groups == ["Admin", "operators"]


def test_edit_user_roles_add_and_remove_success_with_asyncmock():
    """Editing a user = changing Cognito group/role membership via the admin routes."""
    add_group = AsyncMock(return_value={})
    remove_group = AsyncMock(return_value={})

    with patch.object(admin_routes, "add_user_to_group", new=add_group):
        added = asyncio.run(admin_routes.add_role("alice", "Admin"))
    with patch.object(admin_routes, "remove_user_from_group", new=remove_group):
        removed = asyncio.run(admin_routes.remove_role("alice", "operators"))

    add_group.assert_awaited_once_with("alice", "Admin")
    remove_group.assert_awaited_once_with("alice", "operators")
    assert added == {"username": "alice", "role": "Admin", "action": "add"}
    assert removed == {"username": "alice", "role": "operators", "action": "remove"}


def test_deactivate_user_success_with_asyncmock():
    """Deactivation = DELETE /admin/users/{username} -> Cognito delete_user."""
    delete = AsyncMock(return_value={})

    with patch.object(admin_routes, "delete_user", new=delete):
        result = asyncio.run(admin_routes.remove_user("alice"))

    delete.assert_awaited_once_with("alice")
    assert result.username == "alice"
    assert result.deleted is True


USER_ENDPOINTS = [
    ("GET", "/admin/users", None, "list_users"),
    ("POST", "/admin/users", {"email": "new@example.com"}, "create_user"),
    ("DELETE", "/admin/users/alice", None, "delete_user"),
    ("POST", "/admin/users/alice/roles/Admin", None, "add_user_to_group"),
    ("DELETE", "/admin/users/alice/roles/Admin", None, "remove_user_from_group"),
]


@pytest.mark.parametrize("method,path,body,wrapper", USER_ENDPOINTS)
def test_user_routes_return_401_without_credentials(
    client, _cognito_configured, method, path, body, wrapper
):
    upstream = AsyncMock()
    with patch.object(admin_routes, wrapper, new=upstream):
        response = client.request(method, path, json=body)

    assert response.status_code == 401
    upstream.assert_not_awaited()


@pytest.mark.parametrize("method,path,body,wrapper", USER_ENDPOINTS)
def test_user_routes_return_403_for_non_admin(
    client, non_admin_headers, method, path, body, wrapper
):
    upstream = AsyncMock()
    with patch.object(admin_routes, wrapper, new=upstream):
        response = client.request(method, path, headers=non_admin_headers, json=body)

    assert response.status_code == 403
    upstream.assert_not_awaited()


def test_list_users_upstream_error_returns_502_and_logs(caplog):
    upstream = AsyncMock(side_effect=RuntimeError("cognito down"))

    with (
        patch.object(admin_routes, "list_users", new=upstream),
        caplog.at_level("ERROR", logger="admin_routes"),
    ):
        with pytest.raises(HTTPException) as exc_info:
            asyncio.run(admin_routes.get_users())

    upstream.assert_awaited_once_with()
    assert exc_info.value.status_code == 502
    assert exc_info.value.detail == "Cognito admin operation failed: cognito down"
    assert any(
        "Cognito admin list users failed: cognito down" in record.getMessage()
        for record in caplog.records
    )


def test_create_user_upstream_error_returns_502_and_logs(caplog):
    upstream = AsyncMock(side_effect=RuntimeError("cognito down"))
    body = CreateUserRequest(email="bob@example.com")

    with (
        patch.object(admin_routes, "create_user", new=upstream),
        caplog.at_level("ERROR", logger="admin_routes"),
    ):
        with pytest.raises(HTTPException) as exc_info:
            asyncio.run(admin_routes.post_user(body))

    upstream.assert_awaited_once_with("bob@example.com", None, "SUPPRESS")
    assert exc_info.value.status_code == 502
    assert "Cognito admin operation failed: cognito down" in exc_info.value.detail
    assert any(
        "Cognito admin create user failed: cognito down" in record.getMessage()
        for record in caplog.records
    )


def test_deactivate_user_upstream_error_returns_502_and_logs(caplog):
    upstream = AsyncMock(side_effect=RuntimeError("cognito down"))

    with (
        patch.object(admin_routes, "delete_user", new=upstream),
        caplog.at_level("ERROR", logger="admin_routes"),
    ):
        with pytest.raises(HTTPException) as exc_info:
            asyncio.run(admin_routes.remove_user("alice"))

    upstream.assert_awaited_once_with("alice")
    assert exc_info.value.status_code == 502
    assert any(
        "Cognito admin delete user failed: cognito down" in record.getMessage()
        for record in caplog.records
    )


def test_edit_user_role_upstream_error_returns_502_and_logs(caplog):
    upstream = AsyncMock(side_effect=RuntimeError("cognito down"))

    with (
        patch.object(admin_routes, "add_user_to_group", new=upstream),
        caplog.at_level("ERROR", logger="admin_routes"),
    ):
        with pytest.raises(HTTPException) as exc_info:
            asyncio.run(admin_routes.add_role("alice", "Admin"))

    upstream.assert_awaited_once_with("alice", "Admin")
    assert exc_info.value.status_code == 502
    assert any(
        "Cognito admin add role failed: cognito down" in record.getMessage()
        for record in caplog.records
    )
