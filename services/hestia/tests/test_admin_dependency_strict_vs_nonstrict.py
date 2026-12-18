import asyncio
from unittest.mock import AsyncMock, patch

import pytest
from auth.cognito import verifier
from auth.dependencies import require_admin, require_admin_strict
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials


def _credentials():
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials="test-token")


def test_dev_bypass_active_require_admin_strict_denies_with_401(dev_bypass_active):
    with pytest.raises(HTTPException) as exc:
        asyncio.run(require_admin_strict(None))
    assert exc.value.status_code in (401, 403)


def test_dev_bypass_active_non_strict_require_admin_allows(dev_bypass_active):
    assert asyncio.run(require_admin(None)) is None


def test_real_admin_claims_allowed_for_both_dependencies(
    _cognito_configured, admin_claims
):
    verify = AsyncMock(return_value=admin_claims)
    with patch.object(verifier, "verify", verify):
        non_strict = asyncio.run(require_admin(_credentials()))
        strict = asyncio.run(require_admin_strict(_credentials()))
    assert non_strict is admin_claims
    assert strict is admin_claims
    assert verify.await_count == 2


def test_non_admin_claims_denied_with_403_for_both_dependencies(
    _cognito_configured, non_admin_claims
):
    verify = AsyncMock(return_value=non_admin_claims)
    with patch.object(verifier, "verify", verify):
        for dependency in (require_admin, require_admin_strict):
            with pytest.raises(HTTPException) as exc:
                asyncio.run(dependency(_credentials()))
            assert exc.value.status_code == 403
            assert exc.value.detail == "Admin access required (group 'Admin')"


def test_require_admin_strict_fail_closed_403_under_dev_bypass_with_admin_claims(
    dev_bypass_active, admin_claims
):
    from auth.dependencies import DEV_MODE_BYPASS_ACTIVE

    verify = AsyncMock(return_value=admin_claims)
    with patch.object(verifier, "verify", verify):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(require_admin_strict(_credentials()))
    assert exc.value.status_code == 403
    assert "dev-mode bypass" in exc.value.detail.lower()
    verify.assert_not_awaited()
    assert "dev-mode bypass" in require_admin_strict.__doc__.lower()
    assert DEV_MODE_BYPASS_ACTIVE


def test_require_admin_docstring_documents_dev_bypass_and_strict_direction():
    doc = require_admin.__doc__ or ""
    lowered = doc.lower()
    assert "dev-mode" in lowered
    assert "bypass" in lowered
    assert "grants admin privileges" in lowered
    assert "require_admin_strict" in doc
    assert "destructive" in lowered
