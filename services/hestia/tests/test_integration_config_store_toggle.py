import asyncio
import logging
from datetime import datetime
from unittest.mock import AsyncMock, patch

import integration_config_store as store
import pytest
from integration_config_models import IntegrationConfig


def test_enable_routes_through_shared_upsert_path():
    expected = IntegrationConfig(
        id="webhook-1", name="Webhook", enabled=True, app="integration-config"
    )
    upsert = AsyncMock(return_value=expected)
    with patch.object(store, "upsert_integration_config", upsert):
        result = asyncio.run(store.enable_integration("webhook-1", actor="alice"))

    assert result is expected
    upsert.assert_awaited_once_with("webhook-1", enabled=True, actor="alice")


def test_disable_routes_through_shared_upsert_path():
    expected = IntegrationConfig(
        id="webhook-1", name="Webhook", enabled=False, app="integration-config"
    )
    upsert = AsyncMock(return_value=expected)
    with patch.object(store, "upsert_integration_config", upsert):
        result = asyncio.run(store.disable_integration("webhook-1", actor="bob"))

    assert result is expected
    upsert.assert_awaited_once_with("webhook-1", enabled=False, actor="bob")


def test_enable_preserves_created_at_and_refreshes_updated_fields():
    created_at = "2026-12-16T00:00:00+00:00"
    old_updated = "2026-12-16T01:00:00+00:00"
    stored = {
        "id": "webhook-1",
        "app": "integration-config",
        "name": "Webhook",
        "enabled": False,
        "config": {"url": "https://example.com"},
        "actor": "creator",
        "created_at": created_at,
        "updated_at": old_updated,
        "updated_by": "creator",
    }
    put = AsyncMock(return_value=None)
    with (
        patch.object(store, "get_item", AsyncMock(return_value=stored)) as get,
        patch.object(store, "put_item", put),
    ):
        result = asyncio.run(store.enable_integration("webhook-1", actor="alice"))

    assert isinstance(result, IntegrationConfig)
    assert result.enabled is True
    assert result.created_at == created_at
    assert result.updated_by == "alice"
    assert result.actor == "alice"
    assert result.updated_at != old_updated
    assert datetime.fromisoformat(result.updated_at).year == 2026
    assert result.config == {"url": "https://example.com"}
    get.assert_awaited_once_with("integration-config", "webhook-1")
    put.assert_awaited_once()
    args, kwargs = put.await_args
    assert args == ("integration-config", "webhook-1")
    assert kwargs["enabled"] is True
    assert kwargs["created_at"] == created_at
    assert kwargs["updated_by"] == "alice"
    assert kwargs["updated_at"] == result.updated_at
    assert len(put.await_args_list) == 1  # single upsert write path


def test_disable_preserves_created_at_and_refreshes_audit_fields():
    created_at = "2026-12-15T00:00:00+00:00"
    stored = {
        "id": "webhook-1",
        "app": "integration-config",
        "name": "Webhook",
        "enabled": True,
        "config": {},
        "created_at": created_at,
        "updated_at": "2026-12-15T00:00:00+00:00",
        "updated_by": "creator",
    }
    put = AsyncMock(return_value=None)
    with (
        patch.object(store, "get_item", AsyncMock(return_value=stored)),
        patch.object(store, "put_item", put),
    ):
        result = asyncio.run(store.disable_integration("webhook-1", actor="bob"))

    assert result is not None
    assert result.enabled is False
    assert result.created_at == created_at
    assert result.updated_by == "bob"
    put.assert_awaited_once()
    assert put.await_args.kwargs["enabled"] is False
    assert put.await_args.kwargs["created_at"] == created_at


def test_upsert_creates_record_with_created_at_and_logs_info(caplog):
    put = AsyncMock(return_value=None)
    with (
        patch.object(store, "get_item", AsyncMock(return_value=None)),
        patch.object(store, "put_item", put),
        caplog.at_level(logging.INFO, logger="integration_config_store"),
    ):
        result = asyncio.run(
            store.upsert_integration_config(
                "new-1", name="New", enabled=True, actor="ops"
            )
        )

    assert result is not None
    assert result.created_at
    assert result.updated_at == result.created_at
    assert result.updated_by == "ops"
    assert result.app == "integration-config"
    assert any(
        "upserted integration config new-1" in record.getMessage()
        for record in caplog.records
    )


@pytest.mark.parametrize("operation", ["enable_integration", "disable_integration"])
def test_enable_disable_fail_soft_when_upsert_raises(caplog, operation):
    with (
        patch.object(
            store,
            "upsert_integration_config",
            AsyncMock(side_effect=RuntimeError("clio down")),
        ),
        caplog.at_level(logging.ERROR, logger="integration_config_store"),
    ):
        result = asyncio.run(getattr(store, operation)("webhook-1", actor="alice"))

    assert result is None
    assert any(
        record.levelname == "ERROR" and "clio down" in record.getMessage()
        for record in caplog.records
    )


@pytest.mark.parametrize("operation", ["enable_integration", "disable_integration"])
def test_enable_disable_fail_soft_on_clio_errors(caplog, operation):
    created_at = "2026-12-16T00:00:00+00:00"
    stored = {
        "id": "webhook-1",
        "name": "Webhook",
        "enabled": operation == "disable_integration",
        "config": {},
        "created_at": created_at,
        "updated_at": created_at,
        "updated_by": "creator",
    }
    with (
        patch.object(store, "get_item", AsyncMock(return_value=stored)),
        patch.object(
            store, "put_item", AsyncMock(side_effect=RuntimeError("clio write failed"))
        ),
        caplog.at_level(logging.ERROR, logger="integration_config_store"),
    ):
        result = asyncio.run(getattr(store, operation)("webhook-1", actor="alice"))

    assert result is None
    assert any(
        record.levelname == "ERROR"
        and "failed to upsert integration config webhook-1" in record.getMessage()
        and "clio write failed" in record.getMessage()
        for record in caplog.records
    )


def test_compatibility_aliases_and_validation():
    assert store.upsert_integration is store.upsert_integration_config
    assert store.read_integration is store.read_integration_config
    assert store.enable_integration_config is store.enable_integration
    assert store.disable_integration_config is store.disable_integration
    with pytest.raises(ValueError, match="integration_id"):
        asyncio.run(store.upsert_integration_config(" "))
    with pytest.raises(ValueError, match="config"):
        asyncio.run(store.upsert_integration_config("x", config=[]))
