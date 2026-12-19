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
