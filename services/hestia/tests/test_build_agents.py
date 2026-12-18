import asyncio
from unittest.mock import AsyncMock, call, patch

import sophia_routes
from sophia_models import Agent
from sophia_routes import AGENTS_APP, build_agents


def test_build_agents_reads_kv_by_app_and_id_with_asyncmock():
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
            "name": "Sophia",
            "role": "QA",
            "reports_to": "po",
        },
    }
    get_item = AsyncMock(side_effect=lambda app, id_: records.get(id_))

    with patch("sophia_routes.get_item", new=get_item):
        agents = asyncio.run(build_agents(agent_ids=["po", "sophia"]))

    assert get_item.await_args_list == [call("agents", "po"), call("agents", "sophia")]
    assert [agent.id for agent in agents] == ["po", "sophia"]
    assert agents[0] == Agent(
        id="po",
        name="Product Owner",
        role="Backlog ownership",
        reports_to=None,
        created_at="2026-12-01T00:00:00Z",
        updated_at="2026-12-02T00:00:00Z",
    )
    assert agents[1].reports_to == "po"
    assert agents[1].created_at is None


def test_build_agents_missing_kv_entries_return_empty_list_without_raising():
    get_item = AsyncMock(return_value=None)

    with patch("sophia_routes.get_item", new=get_item):
        agents = asyncio.run(build_agents(app="agents", agent_ids=["ghost", "missing"]))

    assert agents == []
    assert get_item.await_count == 2
    assert get_item.await_args_list == [
        call("agents", "ghost"),
        call("agents", "missing"),
    ]


def test_build_agents_skips_missing_keys_and_keeps_found_ones():
    get_item = AsyncMock(
        side_effect=[
            {"id": "po", "name": "Product Owner", "role": "Backlog ownership"},
            None,
        ]
    )

    with patch("sophia_routes.get_item", new=get_item):
        agents = asyncio.run(build_agents(agent_ids=["po", "ghost"]))

    assert [agent.id for agent in agents] == ["po"]


def test_build_agents_tolerates_kv_errors_per_key():
    get_item = AsyncMock(side_effect=RuntimeError("clio down"))

    with patch("sophia_routes.get_item", new=get_item):
        agents = asyncio.run(build_agents(agent_ids=["po"]))

    assert agents == []


def test_build_agents_uses_custom_app_key():
    record = {"id": "orion", "name": "Orion", "role": "Builder"}
    get_item = AsyncMock(return_value=record)

    with patch("sophia_routes.get_item", new=get_item):
        agents = asyncio.run(build_agents(app="custom-agents", agent_ids=["orion"]))

    get_item.assert_awaited_once_with("custom-agents", "orion")
    assert [agent.name for agent in agents] == ["Orion"]


def test_build_agents_skips_malformed_records():
    records = {
        "ghost": {"id": "ghost", "role": "No name"},
        "not-a-dict": "oops",
        "ok": {"id": "ok", "name": "Okay", "role": "Valid"},
    }
    get_item = AsyncMock(side_effect=lambda app, id_: records.get(id_))

    with patch("sophia_routes.get_item", new=get_item):
        agents = asyncio.run(build_agents(agent_ids=["ghost", "not-a-dict", "ok"]))

    assert [agent.id for agent in agents] == ["ok"]


def test_build_agents_lists_app_items_when_no_ids_given():
    items = [
        {"id": "po", "name": "Product Owner", "role": "Backlog ownership"},
        {"id": "sophia", "name": "Sophia", "role": "QA", "reports_to": "po"},
        {"name": "Missing id", "role": "Ignored"},
    ]
    query_items = AsyncMock(return_value=items)

    with patch("sophia_routes.query_items", new=query_items):
        agents = asyncio.run(build_agents())

    query_items.assert_awaited_once_with(AGENTS_APP)
    assert [agent.id for agent in agents] == ["po", "sophia"]


def test_build_agents_empty_listing_returns_empty_list():
    query_items = AsyncMock(return_value=[])

    with patch("sophia_routes.query_items", new=query_items):
        agents = asyncio.run(build_agents())

    assert agents == []


def test_build_agents_listing_error_returns_empty_list():
    query_items = AsyncMock(side_effect=RuntimeError("clio down"))

    with patch("sophia_routes.query_items", new=query_items):
        agents = asyncio.run(build_agents())

    assert agents == []


def test_build_agents_exported_from_sophia_routes_module():
    assert sophia_routes.build_agents is build_agents
