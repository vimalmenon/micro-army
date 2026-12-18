import asyncio

import admin_routes
import pytest
from fastapi import HTTPException
from unittest.mock import AsyncMock, patch


@pytest.mark.parametrize(
    "error",
    [
        RuntimeError("UserNotFoundException: User does not exist."),
        RuntimeError("user not found"),
    ],
)
def test_remove_user_missing_returns_404_clear_detail(error):
    with patch.object(admin_routes, "delete_user", AsyncMock(side_effect=error)):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(admin_routes.remove_user("ghost"))
    assert exc.value.status_code == 404
    assert "ghost" in exc.value.detail
    assert "not found" in exc.value.detail.lower()


def test_remove_user_missing_client_error_response_returns_404():
    error = RuntimeError("boom")
    error.response = {"Error": {"Code": "UserNotFoundException"}}
    with patch.object(admin_routes, "delete_user", AsyncMock(side_effect=error)):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(admin_routes.remove_user("ghost"))
    assert exc.value.status_code == 404


def test_remove_user_missing_route_returns_404(client, admin_headers):
    error = RuntimeError("UserNotFoundException")
    with patch.object(admin_routes, "delete_user", AsyncMock(side_effect=error)):
        response = client.delete("/admin/users/ghost", headers=admin_headers)
    assert response.status_code == 404
    assert response.json()["detail"] == "User 'ghost' not found"


def test_remove_user_upstream_failure_returns_clear_502():
    error = RuntimeError("cognito down")
    with patch.object(admin_routes, "delete_user", AsyncMock(side_effect=error)):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(admin_routes.remove_user("alice"))
    assert exc.value.status_code == 502
    assert exc.value.detail == "Cognito admin operation failed: cognito down"


def test_remove_user_rejects_self_deletion_with_clear_error():
    from auth.cognito import CognitoClaims

    claims = CognitoClaims(
        sub="google_admin",
        email="vimal.webs@gmail.com",
        username="google_admin",
        cognito_groups=["Admin"],
        token_use="access",
    )
    with patch.object(admin_routes, "delete_user", AsyncMock()) as delete:
        for target in ("google_admin", "vimal.webs@gmail.com", "google_admin"):
            with pytest.raises(HTTPException) as exc:
                asyncio.run(admin_routes.remove_user(target, claims=claims))
            assert exc.value.status_code == 400
            assert "own admin account" in exc.value.detail.lower()
    delete.assert_not_awaited()


def test_remove_user_self_deletion_route_returns_400(client, admin_headers):
    with patch.object(admin_routes, "delete_user", AsyncMock()) as delete:
        response = client.delete(
            "/admin/users/vimal.webs@gmail.com", headers=admin_headers
        )
    assert response.status_code == 400
    assert response.json()["detail"] == "Cannot delete your own admin account"
    delete.assert_not_awaited()
