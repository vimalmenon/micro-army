import asyncio
from unittest.mock import AsyncMock, patch

import auth.dependencies as deps
import pytest
from auth.cognito import CognitoClaims, verifier
from config import settings
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials


def _credentials():
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials="test-token")


def test_dev_bypass_strict_raises_403_exact(monkeypatch):
    monkeypatch.setattr(settings, "cognito_user_pool_id", "")
    monkeypatch.setattr(settings, "cognito_app_client_id", "")

    with pytest.raises(HTTPException) as exc:
        asyncio.run(deps.require_admin_strict(None))

    assert exc.value.status_code == 403
    assert "dev-mode bypass active" in exc.value.detail


def test_dev_bypass_require_admin_allows_none(monkeypatch):
    monkeypatch.setattr(settings, "cognito_user_pool_id", "")
    monkeypatch.setattr(settings, "cognito_app_client_id", "")

    assert asyncio.run(deps.require_admin(None)) is None
    assert asyncio.run(deps.require_user(None)) is None


def test_strict_allows_real_admin_claims(_cognito_configured, admin_claims):
    with patch.object(verifier, "verify", AsyncMock(return_value=admin_claims)):
        assert asyncio.run(deps.require_admin_strict(_credentials())) is admin_claims


def test_strict_denies_non_admin_claims(_cognito_configured, non_admin_claims):
    with patch.object(verifier, "verify", AsyncMock(return_value=non_admin_claims)):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(deps.require_admin_strict(_credentials()))

    assert exc.value.status_code == 403
    assert "Admin access required" in exc.value.detail


def test_require_user_configured_missing_credentials_401(_cognito_configured):
    with pytest.raises(HTTPException) as exc:
        asyncio.run(deps.require_user(None))

    assert exc.value.status_code == 401


def test_require_user_verify_value_error_401(_cognito_configured):
    with patch.object(verifier, "verify", AsyncMock(side_effect=ValueError("bad token"))):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(deps.require_user(_credentials()))

    assert exc.value.status_code == 401
    assert exc.value.detail == "bad token"


def test_require_user_returns_claims(_cognito_configured, admin_claims):
    with patch.object(verifier, "verify", AsyncMock(return_value=admin_claims)):
        assert asyncio.run(deps.require_user(_credentials())) is admin_claims


def test_require_admin_missing_credentials_401(_cognito_configured):
    with pytest.raises(HTTPException) as exc:
        asyncio.run(deps.require_admin(None))

    assert exc.value.status_code == 401


def test_require_admin_strict_missing_credentials_401(_cognito_configured):
    with pytest.raises(HTTPException) as exc:
        asyncio.run(deps.require_admin_strict(None))

    assert exc.value.status_code == 401


def test_require_admin_verify_value_error_401(_cognito_configured):
    with patch.object(verifier, "verify", AsyncMock(side_effect=ValueError("bad token"))):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(deps.require_admin(_credentials()))

    assert exc.value.status_code == 401
    assert exc.value.detail == "bad token"


def test_require_admin_empty_admin_group_allows(
    _cognito_configured, admin_claims, monkeypatch
):
    monkeypatch.setattr(settings, "cognito_admin_group_name", "")

    with patch.object(verifier, "verify", AsyncMock(return_value=admin_claims)):
        assert asyncio.run(deps.require_admin(_credentials())) is admin_claims


def test_optional_user_returns_none_missing_or_invalid(
    _cognito_configured, non_admin_claims: CognitoClaims
):
    assert asyncio.run(deps.optional_user(None)) is None

    with patch.object(verifier, "verify", AsyncMock(side_effect=ValueError("bad token"))):
        assert asyncio.run(deps.optional_user(_credentials())) is None

    with patch.object(verifier, "verify", AsyncMock(return_value=non_admin_claims)):
        assert asyncio.run(deps.optional_user(_credentials())) is non_admin_claims


def test_require_internal_rejects_missing_and_invalid_and_accepts_valid(monkeypatch):
    monkeypatch.setattr(settings, "api_key", "secret-key")

    with pytest.raises(HTTPException) as missing:
        asyncio.run(deps.require_internal(None))
    assert missing.value.status_code == 401

    with pytest.raises(HTTPException) as invalid:
        asyncio.run(deps.require_internal("wrong"))
    assert invalid.value.status_code == 401

    assert asyncio.run(deps.require_internal("secret-key")) is None


def test_require_admin_or_internal_accepts_matching_api_key(
    _cognito_configured, monkeypatch
):
    monkeypatch.setattr(settings, "api_key", "secret-key")

    assert asyncio.run(
        deps.require_admin_or_internal(x_api_key="secret-key", credentials=None)
    ) is None

    with pytest.raises(HTTPException) as exc:
        asyncio.run(deps.require_admin_or_internal(x_api_key="nope", credentials=None))

    assert exc.value.status_code == 401
