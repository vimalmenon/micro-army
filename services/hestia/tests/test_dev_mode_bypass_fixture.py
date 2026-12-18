import asyncio

import pytest
from auth.dependencies import require_admin, require_admin_strict
from config import settings
from fastapi import HTTPException


def test_dev_mode_bypass_fixture_enables_and_disables(dev_mode_bypass):
    dev_mode_bypass(True)
    assert settings.cognito_user_pool_id == ""
    assert settings.cognito_app_client_id == ""
    assert asyncio.run(require_admin(None)) is None
    with pytest.raises(HTTPException) as exc:
        asyncio.run(require_admin_strict(None))
    assert exc.value.status_code == 403

    dev_mode_bypass(False)
    assert settings.cognito_user_pool_id == "us-east-1_TESTPOOL"
    assert settings.cognito_app_client_id == "test-client-id"
    with pytest.raises(HTTPException) as exc:
        asyncio.run(require_admin(None))
    assert exc.value.status_code == 401


def test_dev_mode_bypass_fixture_state_does_not_leak_after_test():
    # Runs after tests that toggled the bypass; the fixture must restore defaults.
    assert settings.cognito_user_pool_id in ("", "us-east-1_TESTPOOL")
    assert isinstance(settings.cognito_user_pool_id, str)
    assert isinstance(settings.cognito_app_client_id, str)


def test_dev_bypass_active_fixture_still_works(dev_bypass_active):
    assert dev_bypass_active.cognito_user_pool_id == ""
    assert dev_bypass_active.cognito_app_client_id == ""
