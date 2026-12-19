import logging
from inspect import signature
import asyncio
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

import integration_store as store
import pytest
from athena_client import UpstreamError
from httpx import ConnectError


def test_integration_config_store_read_miss_returns_none():
    get_item = AsyncMock(return_value=None)
    with patch.object(store, "get_item", get_item):
        result = asyncio.run(store.read_integration("does-not-exist"))
    assert result is None
    get_item.assert_awaited_once_with("integrations", "does-not-exist")


def test_integration_config_store_upsert_creates_new_record_with_asyncmock():
    stored = {
        "id": "custom",
        "name": "Custom Hook",
        "type": "webhook",
        "enabled": True,
        "config": {"url": "https://example.com"},
        "created_at": "2026-12-18T00:00:00+00:00",
        "updated_at": "2026-12-18T00:00:00+00:00",
        "updated_by": "alice",
    }
    get_item = AsyncMock(return_value=None)
    put_item = AsyncMock(return_value=stored)
    with (
        patch.object(store, "get_item", get_item),
        patch.object(store, "put_item", put_item),
    ):
        result = asyncio.run(
            store.upsert_integration(
                "custom",
                name="Custom Hook",
                enabled=True,
                config={"url": "https://example.com"},
                actor="alice",
            )
        )

    assert result["id"] == "custom"
    assert result["name"] == "Custom Hook"
    assert result["enabled"] is True
    assert result["updated_by"] == "alice"
    assert datetime.fromisoformat(result["created_at"]).utcoffset() == timedelta(0)
    assert result["created_at"] == result["updated_at"]
    put_item.assert_awaited_once()


def test_integration_config_store_upsert_updates_existing_record():
    existing = {
        "id": "telegram",
        "name": "Telegram Old",
        "type": "telegram",
        "description": "old",
        "enabled": False,
        "config": {"token": "old"},
        "created_at": "2026-12-01T00:00:00+00:00",
        "updated_at": "2026-12-02T00:00:00+00:00",
        "updated_by": "old-actor",
    }
    saved = {
        **existing,
        "name": "Telegram New",
        "enabled": True,
        "updated_by": "bob",
        "updated_at": "2026-12-18T00:00:00+00:00",
    }
    get_item = AsyncMock(return_value=existing)
    put_item = AsyncMock(return_value=saved)
    with (
        patch.object(store, "get_item", get_item),
        patch.object(store, "put_item", put_item),
    ):
        result = asyncio.run(
            store.upsert_integration(
                "telegram", name="Telegram New", enabled=True, actor="bob"
            )
        )

    assert result["id"] == "telegram"
    assert result["name"] == "Telegram New"
    assert result["enabled"] is True
    assert result["updated_by"] == "bob"
    assert result["created_at"] == existing["created_at"]
    put_item.assert_awaited_once()


def test_integration_config_store_enable_disable_toggling_uses_asyncmock():
    existing = {
        "id": "webpush",
        "name": "Web Push",
        "type": "webpush",
        "enabled": True,
        "config": {},
        "created_at": "2026-12-01T00:00:00+00:00",
        "updated_at": "2026-12-02T00:00:00+00:00",
        "updated_by": "admin",
    }
    for target in (False, True):
        get_item = AsyncMock(return_value=existing)
        put_item = AsyncMock(return_value=None)
        with (
            patch.object(store, "get_item", get_item),
            patch.object(store, "put_item", put_item),
        ):
            result = asyncio.run(
                store.set_integration_enabled("webpush", target, actor="ops")
            )
        assert result["enabled"] is target
        assert result["updated_by"] == "ops"
        assert put_item.await_count == 1
        assert put_item.await_args.kwargs["enabled"] is target


def test_integration_config_store_clio_failure_degrades_read_and_list():
    get_item = AsyncMock(side_effect=RuntimeError("clio down"))
    query_items = AsyncMock(side_effect=RuntimeError("clio down"))
    with (
        patch.object(store, "get_item", get_item),
        patch.object(store, "query_items", query_items),
    ):
        webpush = asyncio.run(store.read_integration("webpush"))
        missing = asyncio.run(store.read_integration("unknown"))
        listed = asyncio.run(store.list_integrations())

    assert webpush["id"] == "webpush"
    assert webpush["name"] == "Web Push"
    assert missing is None
    assert [item["id"] for item in listed] == ["webpush", "telegram", "email"]


def test_integration_config_store_clio_write_failure_maps_upstream_error():
    get_item = AsyncMock(return_value=None)
    put_item = AsyncMock(side_effect=ConnectError("clio refused"))
    with (
        patch.object(store, "get_item", get_item),
        patch.object(store, "put_item", put_item),
        pytest.raises(UpstreamError, match="Clio integration write failed"),
    ):
        asyncio.run(store.upsert_integration("webpush", enabled=False))


import asyncio
import logging
from inspect import signature
from unittest.mock import AsyncMock, patch

import httpx

import integration_config_store as config_store


def _saved_item(app, id, **fields):
    return {"app": app, "id": id, **fields}


def test_read_miss_returns_none():
    with patch.object(config_store, "get_item", new=AsyncMock(return_value=None)) as get_item:
        assert asyncio.run(config_store.read_config("slack")) is None

    get_item.assert_awaited_once_with("integration-config", "slack")


def test_read_returns_record():
    record = {"app": "integration-config", "id": "slack", "name": "Slack"}
    with patch.object(config_store, "get_item", new=AsyncMock(return_value=record)):
        assert asyncio.run(config_store.read_config("slack")) == record


def test_read_clio_failure_logs_error_and_returns_none(caplog):
    with patch.object(config_store, "get_item", new=AsyncMock(side_effect=RuntimeError("clio down"))):
        assert asyncio.run(config_store.read_config("slack")) is None

    assert (
        "integration_config_store",
        logging.ERROR,
        "Failed to read integration config slack: clio down",
    ) in caplog.record_tuples


def test_upsert_create_sets_created_and_updated_timestamps_and_logs_info(caplog):
    put_item = AsyncMock(side_effect=_saved_item)
    with (
        patch.object(config_store, "get_item", new=AsyncMock(return_value=None)),
        patch.object(config_store, "put_item", new=put_item),
        caplog.at_level(logging.INFO, logger="integration_config_store"),
    ):
        result = asyncio.run(
            config_store.upsert_config(
                "slack", name="Slack", enabled=True, config={"webhook": "https://x"}, actor="alice"
            )
        )

    put_item.assert_awaited_once()
    assert put_item.await_args.args == ("integration-config", "slack")
    fields = put_item.await_args.kwargs
    assert fields["created_at"] == fields["updated_at"]
    assert fields["updated_by"] == fields["actor"] == "alice"
    assert fields["name"] == "Slack"
    assert fields["config"] == {"webhook": "https://x"}
    assert fields["enabled"] is True
    assert result == {"app": "integration-config", "id": "slack", **fields}
    assert (
        "integration_config_store",
        logging.INFO,
        "Upserted integration config slack by alice",
    ) in caplog.record_tuples


def test_upsert_update_preserves_created_at_and_refreshes_updated_at_and_updated_by():
    original_time = "2026-12-18T00:00:00+00:00"
    existing = {
        "app": "integration-config",
        "id": "slack",
        "name": "Old",
        "enabled": False,
        "config": {},
        "created_at": original_time,
        "updated_at": original_time,
        "updated_by": "old",
    }
    with (
        patch.object(config_store, "get_item", new=AsyncMock(return_value=existing)),
        patch.object(config_store, "put_item", new=AsyncMock(side_effect=_saved_item)),
    ):
        result = asyncio.run(config_store.upsert_config("slack", name="New", enabled=True, actor="bob"))

    assert result["created_at"] == original_time
    assert result["updated_at"] != original_time
    assert result["updated_by"] == result["actor"] == "bob"
    assert result["name"] == "New"
    assert result["enabled"] is True
    assert result["config"] == {}


def test_upsert_put_failure_fail_soft_logs_error_returns_none(caplog):
    with (
        patch.object(config_store, "get_item", new=AsyncMock(return_value=None)),
        patch.object(config_store, "put_item", new=AsyncMock(side_effect=RuntimeError("clio write"))),
    ):
        assert asyncio.run(config_store.upsert_config("slack")) is None

    assert (
        "integration_config_store",
        logging.ERROR,
        "Failed to upsert integration config slack: clio write",
    ) in caplog.record_tuples


def test_upsert_read_failure_does_not_write(caplog):
    put_item = AsyncMock()
    with (
        patch("clio_client.httpx.AsyncClient.get", return_value=httpx.Response(503)),
        patch.object(config_store, "put_item", new=put_item),
    ):
        assert asyncio.run(config_store.upsert_config("slack")) is None

    put_item.assert_not_awaited()
    assert (
        "integration_config_store",
        logging.ERROR,
        "Failed to read integration config slack before upsert: clio get item failed: HTTP 503",
    ) in caplog.record_tuples


def test_public_functions_documented_and_typed():
    for function in (config_store.read_config, config_store.upsert_config):
        assert function.__doc__
        sig = signature(function)
        assert sig.return_annotation is not sig.empty
        assert all(param.annotation is not sig.empty for param in sig.parameters.values())
