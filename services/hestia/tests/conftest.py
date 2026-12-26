"""Conftest — fixtures for Hestia tests."""

import os
from copy import deepcopy
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(autouse=True)
def _set_api_key():
    """Set a test API key for all tests."""
    os.environ["API_KEY"] = "test-api-key"
    yield
    del os.environ["API_KEY"]


@pytest.fixture(autouse=True)
def _disable_health_probe_runner(monkeypatch):
    """Disable the background health probe runner during tests."""
    from config import settings

    monkeypatch.setattr(settings, "health_probe_enabled", False)
    # Keep TestClient startup offline: agent registry migration is exercised
    # directly in test_agent_registry_migration.py.
    monkeypatch.setattr(settings, "agent_registry_migrate_on_startup", False)


@pytest.fixture
def headers():
    """Default headers with valid API key."""
    return {"X-API-Key": "test-api-key"}


@pytest.fixture
def split_store(monkeypatch):
    import grooming
    from clio_client import ClioConflictError

    items = {}

    async def update(
        app,
        identifier,
        fields,
        *,
        remove_fields=(),
        condition_expression=None,
        condition_attr_values=None
    ):
        item = items.setdefault((app, identifier), {})
        if condition_expression and condition_expression.startswith(
            "attribute_not_exists(split_owner)"
        ):
            if (
                item.get("split_owner") not in (None, condition_attr_values[":owner"])
                and item.get("split_owner_expires_at", 0)
                > condition_attr_values[":now"]
            ):
                raise ClioConflictError("already claimed")
        if condition_expression == "split_owner = :owner":
            if item.get("split_owner") != condition_attr_values[":owner"]:
                raise ClioConflictError("claim lost")
        item.update(deepcopy(fields))
        for field in remove_fields:
            item.pop(field, None)
        return deepcopy(item)

    monkeypatch.setattr(grooming, "update_item_fields", update)
    return items


@pytest.fixture(autouse=True)
def _stub_upstream_secret_resolution(monkeypatch):
    """Keep hestia TestClient startup offline: stub upstreams.yaml secret_ref lookup."""
    import upstreams

    monkeypatch.setattr(upstreams, "resolve_secret", lambda ref: {"ref": ref})


@pytest.fixture(autouse=True)
def _stub_delivery_outcome_writes(monkeypatch):
    """Keep agent outcome capture hooks offline for unrelated tests."""
    import delivery_outcomes

    monkeypatch.setattr(
        delivery_outcomes, "record_outcome", AsyncMock(return_value=None)
    )


@pytest.fixture(autouse=True)
def _stub_guardrail_run_capture(monkeypatch):
    """Keep profile guardrail hooks offline for unrelated tests."""
    import profile_guardrails

    monkeypatch.setattr(
        profile_guardrails, "capture_agent_run", AsyncMock(return_value=None)
    )


@pytest.fixture(autouse=True)
def _stub_scope_event_writes(monkeypatch):
    """Keep scope-change event persistence offline for unrelated tests."""
    import scope_events

    monkeypatch.setattr(scope_events, "put_item", AsyncMock(return_value={}))


@pytest.fixture(autouse=True)
def _stub_post_ship_verification(monkeypatch):
    """Keep post-ship verification hooks offline for unrelated tests."""
    import post_ship_verification

    monkeypatch.setattr(
        post_ship_verification,
        "capture_story_completion",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr(
        post_ship_verification,
        "capture_finalize_pending",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr(
        post_ship_verification,
        "capture_reconcile_pending",
        AsyncMock(return_value=None),
    )


@pytest.fixture
def app():
    """Import the app fresh for each test."""
    from src.main import app

    return app


@pytest.fixture
def client(app):
    """FastAPI TestClient."""
    with TestClient(app) as c:
        yield c


@pytest.fixture
def mock_dynamo_scan():
    """Mock dynamo-svc scan endpoint. Returns configured items list."""

    def _make(items: list[dict] | None = None, status: int = 200):
        mock_resp = MagicMock()
        mock_resp.status_code = status
        mock_resp.json.return_value = {"items": items or [], "count": len(items or [])}

        patcher = patch("src.main.httpx.AsyncClient")
        mock_client = patcher.start()
        mock_client.return_value.__aenter__.return_value.post = AsyncMock(
            return_value=mock_resp
        )
        yield mock_client
        patcher.stop()

    return _make


@pytest.fixture
def mock_dynamo_get():
    """Mock dynamo-svc get endpoint."""

    def _make(item: dict | None = None, status: int = 200):
        mock_resp = MagicMock()
        mock_resp.status_code = status
        mock_resp.json.return_value = {"item": item} if item else {}

        patcher = patch("src.main.httpx.AsyncClient")
        mock_client = patcher.start()
        mock_client.return_value.__aenter__.return_value.get = AsyncMock(
            return_value=mock_resp
        )
        yield mock_client
        patcher.stop()

    return _make


@pytest.fixture
def mock_dynamo_put():
    """Mock dynamo-svc put/update endpoint."""

    def _make(status: int = 200):
        mock_resp = MagicMock()
        mock_resp.status_code = status

        patcher = patch("src.main.httpx.AsyncClient")
        mock_client = patcher.start()
        mock_client.return_value.__aenter__.return_value.put = AsyncMock(
            return_value=mock_resp
        )
        yield mock_client
        patcher.stop()

    return _make


@pytest.fixture
def mock_dynamo_delete():
    """Mock dynamo-svc delete endpoint."""

    def _make(status: int = 200):
        mock_resp = MagicMock()
        mock_resp.status_code = status

        patcher = patch("src.main.httpx.AsyncClient")
        mock_client = patcher.start()
        mock_client.return_value.__aenter__.return_value.delete = AsyncMock(
            return_value=mock_resp
        )
        yield mock_client
        patcher.stop()

    return _make


@pytest.fixture
def mock_pythia():
    """Mock Pythia leads endpoints."""

    def _make(data: dict | None = None, status: int = 200):
        mock_resp = MagicMock()
        mock_resp.status_code = status
        mock_resp.json.return_value = data or {}

        patcher = patch("src.main.httpx.AsyncClient")
        mock_client = patcher.start()
        mock_client.return_value.__aenter__.return_value.get = AsyncMock(
            return_value=mock_resp
        )
        mock_client.return_value.__aenter__.return_value.patch = AsyncMock(
            return_value=mock_resp
        )
        yield mock_client, mock_resp
        patcher.stop()

    return _make


SAMPLE_MESSAGE = {
    "id": "msg-123",
    "app": "CA#ContactSubmission",
    "name": "John Doe",
    "email": "john@example.com",
    "subject": "Hello",
    "message": "Test message",
    "read": False,
    "created_at": "2026-06-12T10:00:00Z",
    "updated_at": "2026-06-12T10:00:00Z",
}


@pytest.fixture
def _cognito_configured(monkeypatch):
    """Configure Cognito so require_admin actually enforces auth."""
    from config import settings

    monkeypatch.setattr(settings, "cognito_user_pool_id", "us-east-1_TESTPOOL")
    monkeypatch.setattr(settings, "cognito_app_client_id", "test-client-id")
    monkeypatch.setattr(settings, "cognito_region", "us-east-1")
    monkeypatch.setattr(settings, "cognito_admin_group_name", "Admin")


@pytest.fixture
def admin_headers(_cognito_configured, monkeypatch):
    """Authorization header whose token verifies as an Admin group member."""
    from auth.cognito import CognitoClaims, verifier

    async def _verify(token: str) -> CognitoClaims:
        return CognitoClaims(
            sub="google_admin",
            email="vimal.webs@gmail.com",
            cognito_groups=["Admin"],
            token_use="access",
        )

    monkeypatch.setattr(verifier, "verify", _verify)
    return {"Authorization": "Bearer test-admin-token"}


@pytest.fixture
def non_admin_headers(_cognito_configured, monkeypatch):
    """Authorization header whose token verifies as a NON-admin user."""
    from auth.cognito import CognitoClaims, verifier

    async def _verify(token: str) -> CognitoClaims:
        return CognitoClaims(
            sub="google_user",
            email="someone@gmail.com",
            cognito_groups=[],
            token_use="access",
        )

    monkeypatch.setattr(verifier, "verify", _verify)
    return {"Authorization": "Bearer test-user-token"}


@pytest.fixture
def dev_mode_bypass(monkeypatch):
    """Toggle the dev-mode auth bypass (Cognito unconfigured) and reset it after the test.

    Call with ``True`` to enable the bypass (empty Cognito pool/client ids) or
    ``False`` to disable it (test Cognito settings configured).
    """
    from config import settings

    original_pool = settings.cognito_user_pool_id
    original_client = settings.cognito_app_client_id

    def _toggle(enabled: bool = True) -> None:
        if enabled:
            monkeypatch.setattr(settings, "cognito_user_pool_id", "")
            monkeypatch.setattr(settings, "cognito_app_client_id", "")
        else:
            monkeypatch.setattr(settings, "cognito_user_pool_id", "us-east-1_TESTPOOL")
            monkeypatch.setattr(settings, "cognito_app_client_id", "test-client-id")
            monkeypatch.setattr(settings, "cognito_admin_group_name", "Admin")

    try:
        yield _toggle
    finally:
        monkeypatch.setattr(settings, "cognito_user_pool_id", original_pool)
        monkeypatch.setattr(settings, "cognito_app_client_id", original_client)


@pytest.fixture
def dev_bypass_active(dev_mode_bypass):
    """Auth dev bypass: Cognito is unconfigured so require_admin allows access."""
    from config import settings

    dev_mode_bypass(True)
    return settings


@pytest.fixture
def admin_claims():
    from auth.cognito import CognitoClaims

    return CognitoClaims(
        sub="google_admin",
        email="vimal.webs@gmail.com",
        username="google_admin",
        cognito_groups=["Admin"],
        token_use="access",
    )


@pytest.fixture
def non_admin_claims():
    from auth.cognito import CognitoClaims

    return CognitoClaims(
        sub="google_user",
        email="someone@gmail.com",
        username="google_user",
        cognito_groups=[],
        token_use="access",
    )
