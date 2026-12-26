import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import sophia_routes
from fastapi.testclient import TestClient
from sophia_models import Agent, AgentRegistryEntry, AgentRegistryListResponse


def make_entry() -> AgentRegistryEntry:
    return AgentRegistryEntry(
        id="po",
        name="Product Owner",
        role="Backlog ownership",
        reports_to="oracle",
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        updated_at=datetime(2026, 1, 2, tzinfo=timezone.utc),
        objectives=[
            {
                "text": "Own the backlog at story level",
                "metric": None,
                "source": "role_default",
                "responsibility": "Own the backlog at story level",
                "profile": "admin",
            }
        ],
    )


def test_handler_returns_agent_registry_list_response():
    entry = make_entry()
    with patch(
        "sophia_routes.build_agent_registry", AsyncMock(return_value=[entry])
    ) as build:
        response = asyncio.run(sophia_routes.list_agent_registry(profile="admin"))

    assert isinstance(response, AgentRegistryListResponse)
    data = response.model_dump()
    assert len(data["items"]) == 1
    assert data["items"][0]["role"] == "Backlog ownership"
    assert data["items"][0]["reports_to"] == "oracle"
    assert len(data["items"][0]["objectives"]) == 1
    assert data["items"][0]["objectives"][0]["text"] == "Own the backlog at story level"
    build.assert_awaited_once_with(profile="admin")


def test_handler_registered_on_router():
    paths = {getattr(route, "path", None) for route in sophia_routes.router.routes}
    assert "/agents/registry" in paths
    assert "/agent-registry" in paths
    assert sophia_routes.get_agent_registry is sophia_routes.list_agent_registry
    assert sophia_routes.list_agents_registry is sophia_routes.list_agent_registry


def test_get_agent_registry_endpoint_returns_items(client: TestClient, headers):
    entry = make_entry()
    with patch("sophia_routes.build_agent_registry", AsyncMock(return_value=[entry])):
        resp = client.get("/agents/registry?profile=admin", headers=headers)
        assert client.get("/agent-registry?profile=admin", headers=headers).status_code == 200

    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data["items"], list) and len(data["items"]) == 1
    item = data["items"][0]
    assert item["id"] == "po"
    assert item["role"] == "Backlog ownership"
    assert item["reports_to"] == "oracle"
    assert "created_at" in item and "updated_at" in item
    assert "objectives" in item and len(item["objectives"]) == 1
    assert item["objectives"][0]["text"] == "Own the backlog at story level"


def test_build_agent_registry_derives_profile_aware_objectives():
    agent = type(
        "A",
        (),
        {
            "id": "product-owner",
            "name": "Product Owner",
            "role": "Backlog ownership",
            "reports_to": "oracle",
            "created_at": "2026-01-01T00:00:00Z",
            "updated_at": "2026-01-02T00:00:00Z",
        },
    )()
    profile_data = {"business_intent": {"what": "Automation", "goals": ["Ship"]}}
    with patch.object(
        sophia_routes, "build_agents", AsyncMock(return_value=[agent])
    ), patch.object(
        sophia_routes,
        "resolve_profile",
        AsyncMock(return_value=("completeautomate", profile_data)),
    ), patch.object(
        sophia_routes,
        "derive_objectives",
        return_value=[
            {
                "text": "Own the backlog at story level: Ship",
                "metric": None,
                "source": "profile_intent",
                "responsibility": "Own the backlog at story level",
                "profile": "completeautomate",
            }
        ],
    ) as derive:
        entries = asyncio.run(
            sophia_routes.build_agent_registry(profile="completeautomate")
        )

    assert len(entries) == 1
    assert entries[0].objectives[0]["text"] == "Own the backlog at story level: Ship"
    assert entries[0].objectives[0]["profile"] == "completeautomate"
    derive.assert_called_once_with(
        "product-owner", profile_data, profile_name="completeautomate"
    )


def test_build_agent_registry_filters_agents_disabled_for_profile():
    def agent(agent_id: str, name: str, reports_to: str = "oracle"):
        return type(
            "A",
            (),
            {
                "id": agent_id,
                "name": name,
                "role": "Role",
                "reports_to": reports_to,
                "created_at": "2026-01-01T00:00:00Z",
                "updated_at": "2026-01-02T00:00:00Z",
            },
        )()

    agents = [
        agent("product-owner", "Product Owner"),
        agent("seo", "SEO Agent"),
    ]
    enabled = [sophia_routes.default_record("product-owner")]
    with patch.object(
        sophia_routes, "build_agents", AsyncMock(return_value=agents)
    ), patch.object(
        sophia_routes,
        "resolve_profile",
        AsyncMock(return_value=("admin", {})),
    ), patch.object(
        sophia_routes,
        "list_agent_records",
        AsyncMock(return_value=enabled),
    ) as list_records:
        entries = asyncio.run(sophia_routes.build_agent_registry(profile="admin"))

    assert [entry.id for entry in entries] == ["product-owner"]
    list_records.assert_awaited_once_with(profile="admin")


def test_list_agents_filters_by_profile():
    agents = [
        Agent(
            id="product-owner",
            name="Product Owner",
            role="Role",
            reports_to="oracle",
        ),
        Agent(
            id="seo",
            name="SEO Agent",
            role="Role",
            reports_to="product-owner",
        ),
    ]
    with patch.object(
        sophia_routes, "build_agents", AsyncMock(return_value=agents)
    ), patch.object(
        sophia_routes,
        "list_agent_records",
        AsyncMock(return_value=[sophia_routes.default_record("product-owner")]),
    ) as list_records:
        response = asyncio.run(sophia_routes.list_agents(profile="admin"))

    assert [item.id for item in response.items] == ["product-owner"]
    list_records.assert_awaited_once_with(profile="admin")
