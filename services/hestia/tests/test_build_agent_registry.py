import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, call, patch

import sophia_routes
from sophia_models import AgentRegistryEntry
from sophia_routes import AGENTS_APP, build_agent_registry


def test_build_agent_registry_reads_kv_by_app_and_id():
    records = {
        "po": {
            "app": "agents",
            "id": "po",
            "name": "Product Owner",
            "role": "Backlog ownership",
            "reports_to": None,
            "created_at": "2026-12-01T00:00:00Z",
            "updated_at": "2026-12-02T00:00:00Z",
        },
        "sophia": {
            "app": "agents",
            "id": "sophia",
            "name": "Ask Sophia",
            "role": "Knowledge Assistant",
            "reports_to": "oracle",
        },
    }
    get_item = AsyncMock(side_effect=lambda app, id_: records.get(id_))

    with patch.object(sophia_routes, "get_item", new=get_item):
        entries = asyncio.run(build_agent_registry(agent_ids=["po", "sophia"]))

    get_item.assert_has_awaits([call("agents", "po"), call("agents", "sophia")])
    assert all(isinstance(entry, AgentRegistryEntry) for entry in entries)
    assert [entry.id for entry in entries] == ["po", "sophia"]
    assert entries[0].name == "Product Owner"
    assert entries[0].role == "Backlog ownership"
    assert entries[0].reports_to is None
    assert entries[0].created_at == datetime(2026, 12, 1, tzinfo=timezone.utc)
    assert entries[0].updated_at == datetime(2026, 12, 2, tzinfo=timezone.utc)
    assert entries[1].reports_to == "oracle"
    assert isinstance(entries[1].created_at, datetime)


def test_build_agent_registry_empty_kv_results_return_empty_list():
    get_item = AsyncMock(return_value=None)

    with patch.object(sophia_routes, "get_item", new=get_item):
        entries = asyncio.run(build_agent_registry(agent_ids=["ghost", "missing"]))

    assert entries == []
    assert get_item.await_count == 2


def test_build_agent_registry_lists_empty_app_as_empty_list():
    query_items = AsyncMock(return_value=[])

    with patch.object(sophia_routes, "query_items", new=query_items):
        entries = asyncio.run(build_agent_registry())

    query_items.assert_awaited_once_with(AGENTS_APP)
    assert entries == []


def test_build_agent_registry_uses_clio_listing_and_custom_app():
    rows = [
        {"id": "po", "name": "Product Owner", "role": "Backlog ownership"},
        {"name": "No id", "role": "Ignored"},
    ]
    query_items = AsyncMock(return_value=rows)

    with patch.object(sophia_routes, "query_items", new=query_items):
        entries = asyncio.run(build_agent_registry(app="custom-agents"))

    query_items.assert_awaited_once_with("custom-agents")
    assert [entry.id for entry in entries] == ["po"]
    assert isinstance(entries[0], AgentRegistryEntry)
    assert isinstance(entries[0].created_at, datetime)
