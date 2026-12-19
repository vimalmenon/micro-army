import asyncio
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

import integration_routes
from auth.cognito import CognitoClaims
from auth.dependencies import require_admin
from integration_models import (
    IntegrationListResponse,
    IntegrationResponse,
    IntegrationUpdateRequest,
)

UPDATED_RECORD = {
    "id": "webpush",
    "name": "Web Push",
    "type": "webpush",
    "description": "",
    "enabled": True,
    "config": {},
    "created_at": None,
    "updated_at": "2026-12-18T10:00:00+00:00",
    "updated_by": "admin@example.com",
}


@pytest.fixture
def admin_claims():
    return CognitoClaims(
        sub="admin-sub",
        email="admin@example.com",
        username="admin",
        cognito_groups=["Admin"],
        token_use="access",
    )


def test_integration_non_admin_raises_403_with_pytest_raises(non_admin_headers):
    creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials="test-user-token")
    with pytest.raises(HTTPException) as exc:
        asyncio.run(require_admin(creds))
    assert exc.value.status_code == 403
    assert "Admin access required" in exc.value.detail
    for route in integration_routes.router.routes:
        assert any(dep.call is require_admin for dep in route.dependant.dependencies)


def test_unknown_integration_raises_404_with_pytest_raises():
    message = "unknown integration: nope"
    update_mock = AsyncMock(side_effect=ValueError(message))
    body = IntegrationUpdateRequest(enabled=True)
    with patch.object(integration_routes, "set_integration_enabled", update_mock):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(
                integration_routes.set_integration_enabled_endpoint(
                    "nope", body, claims=None
                )
            )
    assert exc.value.status_code == 404
    assert exc.value.detail == message

    test_mock = AsyncMock(side_effect=ValueError(message))
    with patch.object(integration_routes, "test_integration", test_mock):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(integration_routes.test_integration_endpoint("nope"))
    assert exc.value.status_code == 404
    assert exc.value.detail == message


def test_list_integrations_success_with_asyncmock():
    record = {
        **UPDATED_RECORD,
        "description": "Browser web-push notifications for admins",
        "updated_at": None,
        "updated_by": None,
    }
    list_mock = AsyncMock(return_value=[record])
    with patch.object(integration_routes, "list_integrations", list_mock):
        result = asyncio.run(integration_routes.list_integrations_endpoint())

    list_mock.assert_awaited_once_with()
    assert isinstance(result, IntegrationListResponse)
    assert len(result.items) == 1
    assert result.items[0].id == "webpush"
    assert result.items[0].enabled is True


def test_enable_integration_success_with_asyncmock(admin_claims):
    enable_mock = AsyncMock(return_value=UPDATED_RECORD)
    with patch.object(integration_routes, "set_integration_enabled", enable_mock):
        result = asyncio.run(
            integration_routes.set_integration_enabled_endpoint(
                "webpush", IntegrationUpdateRequest(enabled=True), claims=admin_claims
            )
        )

    enable_mock.assert_awaited_once_with("webpush", True, actor="admin@example.com")
    assert isinstance(result, IntegrationResponse)
    assert result.id == "webpush"
    assert result.enabled is True
    assert result.updated_by == "admin@example.com"


def test_disable_integration_success_with_asyncmock(admin_claims):
    disable_mock = AsyncMock(return_value={**UPDATED_RECORD, "enabled": False})
    with patch.object(integration_routes, "set_integration_enabled", disable_mock):
        result = asyncio.run(
            integration_routes.set_integration_enabled_endpoint(
                "webpush", IntegrationUpdateRequest(enabled=False), claims=admin_claims
            )
        )

    disable_mock.assert_awaited_once_with("webpush", False, actor="admin@example.com")
    assert isinstance(result, IntegrationResponse)
    assert result.enabled is False
