import logging
from unittest.mock import AsyncMock, patch

import admin_routes
from auth.dependencies import require_admin
from fastapi.routing import APIRoute
from sophia_routes import router as sophia_router

ROLE_URL = "/admin/users/alice/roles"


def test_assign_admin_role_is_registered_with_admin_dependency():
    route = next(
        route
        for route in sophia_router.routes
        if isinstance(route, APIRoute)
        and route.path == "/admin/users/{username}/roles/{role}"
        and "POST" in route.methods
    )
    assert any(dep.call is require_admin for dep in route.dependant.dependencies)


def test_assign_admin_role_rejects_unknown_role(client, admin_headers):
    with patch.object(admin_routes, "add_user_to_group", AsyncMock()) as upstream:
        response = client.post(f"{ROLE_URL}/superadmin", headers=admin_headers)

    assert response.status_code == 400
    assert response.json()["detail"] == "Unknown role 'superadmin'"
    upstream.assert_not_awaited()


def test_assign_admin_role_succeeds(client, admin_headers, caplog):
    with (
        patch.object(
            admin_routes, "add_user_to_group", AsyncMock(return_value={})
        ) as upstream,
        caplog.at_level(logging.INFO, logger="sophia_routes"),
    ):
        response = client.post(f"{ROLE_URL}/Admin", headers=admin_headers)

    assert response.status_code == 200
    assert response.json() == {"username": "alice", "role": "Admin", "action": "add"}
    upstream.assert_awaited_once_with("alice", "Admin")
    assert ("sophia_routes", logging.INFO, "Assigned role Admin to user alice") in (
        caplog.record_tuples
    )


def test_assign_admin_role_maps_upstream_error_to_502(client, admin_headers, caplog):
    upstream = AsyncMock(side_effect=RuntimeError("cognito down"))
    with patch.object(admin_routes, "add_user_to_group", upstream):
        response = client.post(f"{ROLE_URL}/Admin", headers=admin_headers)

    assert response.status_code == 502
    assert "Cognito admin operation failed" in response.json()["detail"]
    assert (
        "sophia_routes",
        logging.ERROR,
        "Cognito admin add role failed: cognito down",
    ) in caplog.record_tuples


def test_assign_admin_role_requires_admin(client, non_admin_headers):
    url = f"{ROLE_URL}/Admin"
    with patch.object(admin_routes, "add_user_to_group", AsyncMock()) as upstream:
        assert client.post(url).status_code == 401
        assert client.post(url, headers=non_admin_headers).status_code == 403

    upstream.assert_not_awaited()
