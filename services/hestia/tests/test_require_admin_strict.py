import asyncio
import inspect
import logging
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from auth.cognito import CognitoClaims, verifier
from auth.dependencies import require_admin, require_admin_strict
from config import settings


def test_require_admin_strict_is_async_annotated_with_docstring():
    assert inspect.iscoroutinefunction(require_admin_strict)
    assert "CognitoClaims" in str(
        inspect.signature(require_admin_strict).return_annotation
    )
    docstring = inspect.getdoc(require_admin_strict)
    assert docstring
    assert "Cognito" in docstring
    assert "dev" in docstring.lower()
    assert "bypass" in docstring.lower()


@pytest.mark.parametrize(
    "missing_setting", ["cognito_user_pool_id", "cognito_app_client_id"]
)
def test_require_admin_strict_denies_dev_bypass_and_logs(
    _cognito_configured, monkeypatch, caplog, missing_setting
):
    monkeypatch.setattr(settings, missing_setting, "")
    verify = AsyncMock()
    monkeypatch.setattr(verifier, "verify", verify)
    credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials="tok")

    with caplog.at_level(logging.WARNING, logger="auth.dependencies"):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(require_admin_strict(credentials))

    assert exc.value.status_code == 401
    assert "Cognito" in exc.value.detail
    assert "dev auth bypass" in exc.value.detail
    assert any(
        rec.name == "auth.dependencies"
        and rec.levelno == logging.WARNING
        and "require_admin_strict" in rec.getMessage()
        and "dev auth bypass" in rec.getMessage()
        for rec in caplog.records
    )
    verify.assert_not_awaited()


def test_require_admin_strict_allows_configured_admin(_cognito_configured, monkeypatch):
    async def _verify(token: str) -> CognitoClaims:
        return CognitoClaims(
            sub="admin-sub",
            email="admin@example.com",
            cognito_groups=["Admin"],
            token_use="access",
        )

    monkeypatch.setattr(verifier, "verify", _verify)
    credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials="admin-tok")

    result = asyncio.run(require_admin_strict(credentials))

    assert isinstance(result, CognitoClaims)
    assert result.sub == "admin-sub"
    assert "Admin" in result.cognito_groups


def test_require_admin_strict_rejects_configured_non_admin_403(
    _cognito_configured, monkeypatch
):
    async def _verify(token: str) -> CognitoClaims:
        return CognitoClaims(
            sub="user-sub",
            email="user@example.com",
            cognito_groups=[],
            token_use="access",
        )

    monkeypatch.setattr(verifier, "verify", _verify)
    credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials="user-tok")

    with pytest.raises(HTTPException) as exc:
        asyncio.run(require_admin_strict(credentials))

    assert exc.value.status_code == 403
    assert exc.value.detail == "Admin access required (group 'Admin')"


def test_require_admin_unchanged_dev_bypass_returns_none(
    _cognito_configured, monkeypatch
):
    monkeypatch.setattr(settings, "cognito_user_pool_id", "")
    monkeypatch.setattr(settings, "cognito_app_client_id", "")
    credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials="tok")

    assert asyncio.run(require_admin(credentials)) is None
    assert asyncio.run(require_admin(None)) is None
