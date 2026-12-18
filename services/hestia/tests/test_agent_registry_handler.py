import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import sophia_routes
from fastapi.testclient import TestClient
from sophia_models import AgentRegistryEntry, AgentRegistryListResponse


def make_entry() -> AgentRegistryEntry:
    return AgentRegistryEntry(
        id="po",
        name="Product Owner",
        role="Backlog ownership",
        reports_to="oracle",
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        updated_at=datetime(2026, 1, 2, tzinfo=timezone.utc),
    )


def test_handler_returns_agent_registry_list_response():
    entry = make_entry()
    with patch(
        "sophia_routes.build_agent_registry", AsyncMock(return_value=[entry])
    ) as build:
        response = asyncio.run(sophia_routes.list_agent_registry())

    assert isinstance(response, AgentRegistryListResponse)
    data = response.model_dump()
    assert len(data["items"]) == 1
    assert data["items"][0]["role"] == "Backlog ownership"
    assert data["items"][0]["reports_to"] == "oracle"
    build.assert_awaited_once_with()


def test_handler_registered_on_router():
    paths = {getattr(route, "path", None) for route in sophia_routes.router.routes}
    assert "/agents/registry" in paths
    assert "/agent-registry" in paths
    assert sophia_routes.get_agent_registry is sophia_routes.list_agent_registry
    assert sophia_routes.list_agents_registry is sophia_routes.list_agent_registry


def test_get_agent_registry_endpoint_returns_items(client: TestClient, headers):
    entry = make_entry()
    with patch("sophia_routes.build_agent_registry", AsyncMock(return_value=[entry])):
        resp = client.get("/agents/registry", headers=headers)
        assert client.get("/agent-registry", headers=headers).status_code == 200

    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data["items"], list) and len(data["items"]) == 1
    item = data["items"][0]
    assert item["id"] == "po"
    assert item["role"] == "Backlog ownership"
    assert item["reports_to"] == "oracle"
    assert "created_at" in item and "updated_at" in item
