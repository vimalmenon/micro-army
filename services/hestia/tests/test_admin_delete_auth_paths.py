import asyncio
import logging
from unittest.mock import AsyncMock, patch

import admin_routes
import pytest
from auth.cognito import CognitoClaims, verifier
from auth.dependencies import require_admin_strict
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials


def test_delete_user_non_admin_403_detail_uses_configured_group(
    _cognito_configured, monkeypatch
):
    async def _verify(_token: str) -> CognitoClaims:
        return CognitoClaims(
            sub="google_user",
            email="user@example.com",
            cognito_groups=[],
            token_use="access",
        )

    monkeypatch.setattr(verifier, "verify", _verify)
    credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials="tok")
    delete = AsyncMock()
    with patch.object(admin_routes, "delete_user", delete):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(require_admin_strict(credentials))
    assert exc.value.status_code == 403
    assert exc.value.detail == "Admin access required (group 'Admin')"
    delete.assert_not_awaited()


def test_delete_user_missing_user_404_detail_clear():
    missing = AsyncMock(side_effect=RuntimeError("UserNotFoundException"))
    with patch.object(admin_routes, "delete_user", missing):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(admin_routes.remove_user("ghost", claims=None))
    assert exc.value.status_code == 404
    assert exc.value.detail == "User 'ghost' not found"


def test_delete_user_upstream_cognito_failure_is_clear_not_500(caplog):
    failure = AsyncMock(side_effect=RuntimeError("cognito down"))
    with (
        patch.object(admin_routes, "delete_user", failure),
        caplog.at_level(logging.ERROR, logger="admin_routes"),
        pytest.raises(HTTPException) as exc,
    ):
        asyncio.run(admin_routes.remove_user("alice", claims=None))
    assert exc.value.status_code == 502
    assert exc.value.detail == "Cognito admin operation failed: cognito down"
    assert "Cognito admin delete user failed: cognito down" in caplog.messages
