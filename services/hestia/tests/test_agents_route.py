import asyncio
from unittest.mock import AsyncMock, patch

import sophia_routes
from sophia_models import Agent


def test_build_agents_reads_clio_kv_and_populates_fields():
    with patch(
        "sophia_routes.query_items",
        AsyncMock(
            return_value=[
                {
                    "id": "oracle",
                    "name": "Oracle",
                    "role": "Coordinator",
                    "reports_to": None,
                    "created_at": "2026-01-01T00:00:00+00:00",
                    "updated_at": "2026-01-02T00:00:00+00:00",
                },
                {
                    "id": "po",
                    "name": "Product Owner",
                    "role": "Backlog ownership",
                    "reports_to": "oracle",
                },
                {"id": "", "name": "skip"},
                "bad",
            ]
        ),
    ) as query:
        result = asyncio.run(sophia_routes.build_agents())

    assert len(result) == 2
    assert result[0].id == "oracle" and result[0].role == "Coordinator"
    assert result[0].name == "Oracle" and result[0].reports_to is None
    assert result[0].created_at == "2026-01-01T00:00:00+00:00"
    assert result[0].updated_at == "2026-01-02T00:00:00+00:00"
    assert result[1].role == "Backlog ownership" and result[1].reports_to == "oracle"
    query.assert_awaited_once_with("agents")


def test_build_agents_fails_soft_when_query_raises():
    with patch(
        "sophia_routes.query_items", AsyncMock(side_effect=RuntimeError("clio down"))
    ):
        assert asyncio.run(sophia_routes.build_agents()) == []


def test_list_agents_handler_returns_agent_list_response():
    agent = Agent(
        id="po", name="Product Owner", role="Backlog ownership", reports_to="oracle"
    )
    with patch("sophia_routes.build_agents", AsyncMock(return_value=[agent])):
        response = asyncio.run(sophia_routes.list_agents())

    assert isinstance(response, sophia_routes.AgentListResponse)
    payload = response.model_dump()
    assert "items" in payload
    assert len(payload["items"]) == 1
    item = payload["items"][0]
    assert item["role"] == "Backlog ownership" and item["reports_to"] == "oracle"


def test_get_agents_endpoint_returns_200_items(client, headers):
    agent = Agent(
        id="po", name="Product Owner", role="Backlog ownership", reports_to="oracle"
    )
    with patch("sophia_routes.build_agents", AsyncMock(return_value=[agent])):
        resp = client.get("/agents", headers=headers)

    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data["items"], list) and len(data["items"]) == 1
    item = data["items"][0]
    assert item["role"] == "Backlog ownership" and item["reports_to"] == "oracle"
