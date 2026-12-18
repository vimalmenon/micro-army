import inspect
import logging
from unittest.mock import AsyncMock, patch

import admin_routes
from auth.dependencies import require_admin_strict
from fastapi.routing import APIRoute
from sophia_models import AdminDeleteUserResponse
from sophia_routes import router as sophia_router

DELETE_URL = "/admin/users/alice"


def test_delete_user_route_registered_with_require_admin_strict():
    route = next(
        route
        for route in sophia_router.routes
        if isinstance(route, APIRoute)
        and route.path == "/admin/users/{username}"
        and "DELETE" in route.methods
    )
    assert inspect.iscoroutinefunction(route.endpoint)
    assert inspect.getdoc(route.endpoint)
    assert inspect.signature(route.endpoint).return_annotation is AdminDeleteUserResponse
    assert route.response_model is AdminDeleteUserResponse
    dependencies = {dep.name: dep.call for dep in route.dependant.dependencies}
    assert dependencies == {None: require_admin_strict, "claims": require_admin_strict}


def test_delete_user_returns_confirmation(client, admin_headers):
    with patch.object(admin_routes, "delete_user", AsyncMock(return_value={})) as delete:
        response = client.delete(DELETE_URL, headers=admin_headers)

    assert response.status_code == 200
    assert response.json() == {"username": "alice", "deleted": True}
    delete.assert_awaited_once_with("alice")


def test_delete_user_rejects_missing_credentials(client, _cognito_configured):
    with patch.object(admin_routes, "delete_user", AsyncMock()) as delete:
        response = client.delete(DELETE_URL)

    assert response.status_code == 401
    delete.assert_not_awaited()


def test_delete_user_rejects_non_admin(client, non_admin_headers):
    with patch.object(admin_routes, "delete_user", AsyncMock()) as delete:
        response = client.delete(DELETE_URL, headers=non_admin_headers)

    assert response.status_code == 403
    delete.assert_not_awaited()


def test_delete_user_logs_cognito_error_and_returns_502(client, admin_headers, caplog):
    delete = AsyncMock(side_effect=RuntimeError("cognito down"))
    with (
        patch.object(admin_routes, "delete_user", delete),
        caplog.at_level(logging.ERROR, logger="sophia_routes"),
    ):
        response = client.delete(DELETE_URL, headers=admin_headers)

    assert response.status_code == 502
    assert "Cognito admin operation failed" in response.json()["detail"]
    assert (
        "sophia_routes",
        logging.ERROR,
        "Cognito AdminDeleteUser failed for alice: cognito down",
    ) in caplog.record_tuples
