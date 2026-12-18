import asyncio
import logging
from unittest.mock import AsyncMock, patch

import admin_routes
import pytest
from auth.dependencies import require_admin_strict
from fastapi import HTTPException
from fastapi.routing import APIRoute
import sophia_routes
from sophia_routes import router as sophia_router

ROLE_URL = "/admin/users/alice/roles"


def _role_post_route():
    return next(
        route
        for route in sophia_router.routes
        if isinstance(route, APIRoute)
        and route.path == "/admin/users/{username}/roles/{role}"
        and "POST" in route.methods
    )


def test_role_post_registered_with_require_admin_strict():
    route = _role_post_route()
    assert any(dep.call is require_admin_strict for dep in route.dependant.dependencies)


def test_role_post_unknown_role_returns_400_without_cognito_call(client, admin_headers):
    upstream = AsyncMock()
    with patch.object(admin_routes, "add_user_to_group", upstream):
        response = client.post(f"{ROLE_URL}/superadmin", headers=admin_headers)
    assert response.status_code == 400
    assert response.json()["detail"] == "Unknown role 'superadmin'"
    upstream.assert_not_awaited()


def test_role_post_success_logs_info_and_calls_add_group(caplog):
    with (
        patch.object(
            admin_routes, "add_user_to_group", AsyncMock(return_value={})
        ) as add,
        caplog.at_level(logging.INFO, logger=sophia_routes.__name__),
    ):
        result = asyncio.run(sophia_routes.assign_admin_role("alice", "Admin"))

    assert result == {"username": "alice", "role": "Admin", "action": "add"}
    add.assert_awaited_once_with("alice", "Admin")
    assert "Assigned role Admin to user alice" in caplog.messages


def test_role_post_cognito_exception_returns_502_and_logs_error(caplog):
    error = AsyncMock(side_effect=RuntimeError("cognito down"))
    with (
        patch.object(admin_routes, "add_user_to_group", error),
        caplog.at_level(logging.ERROR, logger=sophia_routes.__name__),
    ):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(sophia_routes.assign_admin_role("alice", "Admin"))
    assert exc.value.status_code == 502
    assert "Cognito admin operation failed: cognito down" in exc.value.detail
    error.assert_awaited_once_with("alice", "Admin")
    assert "Cognito admin add role failed: cognito down" in caplog.messages
