import inspect
import logging
from unittest.mock import AsyncMock, call, patch

import admin_routes
import sophia_routes
from auth.dependencies import require_admin_strict
from fastapi.routing import APIRoute
from sophia_models import CreateUserRequest, UserListItem
from sophia_routes import router as sophia_router

CREATE_URL = "/admin/users"


def test_create_user_route_registered_with_require_admin_strict():
    routes = [
        route
        for route in sophia_router.routes
        if isinstance(route, APIRoute)
        and route.path == CREATE_URL
        and "POST" in route.methods
    ]
    assert len(routes) == 1
    route = routes[0]
    assert inspect.iscoroutinefunction(route.endpoint)
    assert inspect.getdoc(route.endpoint)
    assert inspect.signature(route.endpoint).return_annotation is UserListItem
    assert route.response_model is UserListItem
    assert route.status_code == 201
    assert any(dep.call is require_admin_strict for dep in route.dependant.dependencies)


def test_create_user_returns_created_user_and_logs_info(client, admin_headers, caplog):
    raw = {
        "User": {
            "Username": "cognito-username",
            "Attributes": [{"Name": "email", "Value": "new@example.com"}],
            "UserStatus": "FORCE_CHANGE_PASSWORD",
            "Enabled": True,
        }
    }
    create = AsyncMock(return_value=raw)
    add = AsyncMock(return_value={})

    with (
        patch.object(admin_routes, "create_user", create),
        patch.object(admin_routes, "add_user_to_group", add),
        caplog.at_level(logging.INFO, logger="sophia_routes"),
    ):
        response = client.post(
            CREATE_URL,
            json={
                "email": "new@example.com",
                "temporary_password": "Temp-123!",
                "groups": ["Admin", "operators"],
                "message_action": "RESEND",
            },
            headers=admin_headers,
        )

    assert response.status_code == 201
    assert response.json() == {
        "username": "cognito-username",
        "email": "new@example.com",
        "status": "FORCE_CHANGE_PASSWORD",
        "enabled": True,
        "groups": ["Admin", "operators"],
        "created_at": None,
        "last_modified_at": None,
    }
    create.assert_awaited_once_with("new@example.com", "Temp-123!", "RESEND")
    assert add.await_args_list == [
        call("cognito-username", "Admin"),
        call("cognito-username", "operators"),
    ]
    assert (
        "sophia_routes",
        logging.INFO,
        "Created admin user cognito-username",
    ) in caplog.record_tuples


def test_create_user_validates_request_model(client, admin_headers):
    create = AsyncMock()

    with patch.object(admin_routes, "create_user", create):
        response = client.post(CREATE_URL, json={}, headers=admin_headers)

    assert response.status_code == 422
    create.assert_not_awaited()


def test_create_user_duplicate_returns_409_client_error(client, admin_headers, caplog):
    duplicate = AsyncMock(
        side_effect=RuntimeError("UsernameExistsException: User already exists")
    )

    with (
        patch.object(admin_routes, "create_user", duplicate),
        caplog.at_level(logging.ERROR, logger="sophia_routes"),
    ):
        response = client.post(
            CREATE_URL, json={"email": "dup@example.com"}, headers=admin_headers
        )

    assert response.status_code == 409
    assert "already exists" in response.json()["detail"]
    assert (
        "sophia_routes",
        logging.ERROR,
        "Cognito admin create user failed: UsernameExistsException: User already exists",
    ) in caplog.record_tuples


def test_create_user_upstream_failure_returns_clear_502(client, admin_headers):
    failing = AsyncMock(side_effect=RuntimeError("cognito down"))

    with patch.object(admin_routes, "create_user", failing):
        response = client.post(
            CREATE_URL, json={"email": "new@example.com"}, headers=admin_headers
        )

    assert response.status_code == 502
    assert response.json()["detail"] == "Cognito admin operation failed: cognito down"


def test_create_user_rejects_non_admin(client, non_admin_headers):
    create = AsyncMock()

    with patch.object(admin_routes, "create_user", create):
        response = client.post(
            CREATE_URL, json={"email": "new@example.com"}, headers=non_admin_headers
        )

    assert response.status_code == 403
    create.assert_not_awaited()


def test_admin_create_user_helper_uses_defaults_and_returns_item():
    import asyncio

    create = AsyncMock(
        return_value={
            "User": {
                "Username": "bob",
                "Attributes": [{"Name": "email", "Value": "bob@example.com"}],
                "UserStatus": "FORCE_CHANGE_PASSWORD",
                "Enabled": True,
            }
        }
    )
    with patch.object(admin_routes, "create_user", create):
        result = asyncio.run(sophia_routes.admin_create_user("bob@example.com"))

    create.assert_awaited_once_with("bob@example.com", None, "SUPPRESS")
    assert isinstance(result, UserListItem)
    assert result.username == "bob"
    assert result.groups == []
    assert CreateUserRequest(email="bob@example.com").message_action == "SUPPRESS"
