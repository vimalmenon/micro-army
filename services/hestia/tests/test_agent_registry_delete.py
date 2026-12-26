import asyncio
import json
from unittest.mock import AsyncMock

import agent_registry as registry
from agent_objectives import ROLE_CATALOG


def test_delete_agent_record_tombstones_and_reparents_children(monkeypatch):
    put_item = AsyncMock(return_value={})
    monkeypatch.setattr(registry, "put_item", put_item)
    records = list(registry.default_registry().values())
    monkeypatch.setattr(registry, "list_agent_records", AsyncMock(return_value=records))

    deleted = asyncio.run(registry.delete_agent_record("product-owner"))

    assert deleted is True
    calls = {call.args[1]: call.kwargs for call in put_item.await_args_list}
    assert calls["product-owner"]["deleted"] is True
    assert calls["product-owner"]["agent_id"] == "product-owner"
    assert calls["quality-analyst"]["parent_id"] == "oracle"
    assert calls["code-analyst"]["parent_id"] == "oracle"


def test_delete_agent_record_unknown_returns_false_without_writes(monkeypatch):
    put_item = AsyncMock(return_value={})
    monkeypatch.setattr(registry, "put_item", put_item)
    monkeypatch.setattr(registry, "list_agent_records", AsyncMock(return_value=[]))

    assert asyncio.run(registry.delete_agent_record("ghost")) is False
    assert asyncio.run(registry.delete_agent_record("   ")) is False
    put_item.assert_not_awaited()


def test_tombstoned_records_are_hidden_from_get_and_list(monkeypatch):
    tombstone = {"agent_id": "oracle", "id": "oracle", "deleted": True}
    monkeypatch.setattr(registry, "get_item", AsyncMock(return_value=tombstone))
    assert asyncio.run(registry.get_agent_record("oracle")) is None

    custom_tombstone = {"agent_id": "custom", "deleted": True}
    monkeypatch.setattr(
        registry,
        "query_items",
        AsyncMock(return_value=[tombstone, custom_tombstone]),
    )
    records = asyncio.run(registry.list_agent_records())
    ids = {record.agent_id for record in records}
    assert "oracle" not in ids
    assert "custom" not in ids
    assert "product-owner" in ids
