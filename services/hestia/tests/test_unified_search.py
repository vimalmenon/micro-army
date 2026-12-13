import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

from athena_client import UpstreamError
from unified_search import _search_leads, _search_messages, search_all


class FakeResponse:
    def __init__(self, status_code=200, data=None):
        self.status_code = status_code
        self._data = data or {}

    def json(self):
        return self._data


class FakeClient:
    def __init__(self, response):
        self.get = AsyncMock(return_value=response)
        self.post = AsyncMock(return_value=response)

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return None


def test_search_all_returns_categorized_results_and_counts():
    leads = [{"id": "lead-1", "title": "AI lead"}]
    messages = [{"id": "message-1", "message": "AI message"}]
    client = FakeClient(FakeResponse(200, {"leads": leads, "items": messages}))

    with (
        patch(
            "unified_search.search_articles",
            new=AsyncMock(return_value=[{"id": "wiki-1"}]),
        ),
        patch(
            "unified_search.search_logs",
            new=AsyncMock(return_value={"entries": [{"line": "AI log"}]}),
        ),
        patch("unified_search.httpx.AsyncClient", return_value=client),
    ):
        result = asyncio.run(search_all("AI"))

    assert result["counts"] == {"wiki": 1, "logs": 1, "leads": 1, "messages": 1}
    assert result["leads"] == leads
    assert result["messages"] == messages


def test_search_all_fails_soft_for_wiki():
    client = FakeClient(
        FakeResponse(
            200,
            {
                "leads": [{"id": "lead-1", "title": "AI"}],
                "items": [{"id": "message-1", "message": "AI"}],
            },
        )
    )

    with (
        patch(
            "unified_search.search_articles",
            new=AsyncMock(side_effect=UpstreamError("offline")),
        ),
        patch(
            "unified_search.search_logs",
            new=AsyncMock(return_value={"entries": []}),
        ),
        patch("unified_search.httpx.AsyncClient", return_value=client),
    ):
        result = asyncio.run(search_all("AI"))

    assert result["wiki"] == []
    assert result["leads"]
    assert result["messages"]


def test_search_leads_filters_case_insensitively_and_handles_non_200():
    leads = [
        {"id": "match", "title": "Important Prospect"},
        {"id": "other", "company": "Unrelated"},
    ]

    client = FakeClient(FakeResponse(200, {"leads": leads}))
    with patch("unified_search.httpx.AsyncClient", return_value=client):
        assert asyncio.run(_search_leads("PROSPECT", 20)) == [leads[0]]

    client = FakeClient(FakeResponse(503))
    with patch("unified_search.httpx.AsyncClient", return_value=client):
        assert asyncio.run(_search_leads("prospect", 20)) == []


def test_search_messages_filters_case_insensitively_and_handles_exception():
    messages = [
        {
            "id": "match",
            "name": "Jane Doe",
            "email": "jane@example.com",
            "message": "",
        },
        {"id": "other", "name": "John Doe", "message": "Unrelated"},
    ]

    client = FakeClient(FakeResponse(200, {"items": messages}))
    with patch("unified_search.httpx.AsyncClient", return_value=client):
        assert asyncio.run(_search_messages("JANE@EXAMPLE", 20)) == [messages[0]]

    client = MagicMock()
    client.__aenter__ = AsyncMock(side_effect=RuntimeError("offline"))
    with patch("unified_search.httpx.AsyncClient", return_value=client):
        assert asyncio.run(_search_messages("jane", 20)) == []


def test_search_route_requires_admin_and_returns_search_result(client, admin_headers):
    result = {
        "query": "AI",
        "wiki": [],
        "logs": [],
        "leads": [],
        "messages": [],
        "counts": {"wiki": 0, "logs": 0, "leads": 0, "messages": 0},
    }

    with (
        patch("src.main.search_all", new=AsyncMock(return_value=result)) as search,
        patch("src.main.httpx.AsyncClient"),
    ):
        assert client.post("/api/v1/search", json={"query": "AI"}).status_code == 401
        response = client.post(
            "/api/v1/search",
            json={"query": "AI"},
            headers=admin_headers,
        )

    assert response.status_code == 200
    assert response.json() == result
    search.assert_awaited_once_with("AI", 20, 60)
