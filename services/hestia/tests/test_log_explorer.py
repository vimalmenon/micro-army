import asyncio
from unittest.mock import AsyncMock, patch

from log_explorer import search_logs
from loki_client import list_app_labels, query_log_entries


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self.payload = payload
        self.status_code = status_code
        self.text = ""

    def json(self):
        return self.payload


class FakeClient:
    def __init__(self, response):
        self.response = response
        self.calls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_value, traceback):
        return None

    async def get(self, url, params=None, headers=None):
        self.calls.append({"url": url, "params": params, "headers": headers})
        return self.response


def test_search_logs_builds_service_and_error_query():
    entries = [{"ts": 100, "line": "error: failed request", "app": "hestia"}]

    with patch("log_explorer.query_log_entries", new=AsyncMock(return_value=entries)) as query:
        result = asyncio.run(search_logs("hestia", "error", 60, 100))

    assert result["entries"] == entries
    assert 'app="hestia"' in result["query"]
    query.assert_awaited_once_with(result["query"], 100, 60)


def test_search_logs_uses_literal_filter_for_plain_text():
    with patch("log_explorer.query_log_entries", new=AsyncMock(return_value=[])) as query:
        result = asyncio.run(search_logs(None, "checkout", 30, 50))

    assert '|= "checkout"' in result["query"]
    assert result["entries"] == []


def test_query_log_entries_parses_range_entries_in_ascending_order():
    client = FakeClient(
        FakeResponse(
            {
                "data": {
                    "result": [
                        {
                            "stream": {"app": "hestia"},
                            "values": [["200", "newer"], ["100", "older"]],
                        },
                        {"stream": {}, "values": [["150", "middle"]]},
                    ]
                }
            }
        )
    )

    with (
        patch("loki_client.httpx.AsyncClient", return_value=client),
        patch("loki_client.time.time", return_value=1000),
    ):
        result = asyncio.run(query_log_entries('{namespace="microservices"}', 100, 5))

    assert result == [
        {"ts": 100, "line": "older", "app": "hestia"},
        {"ts": 150, "line": "middle", "app": ""},
        {"ts": 200, "line": "newer", "app": "hestia"},
    ]
    assert client.calls[0]["url"].endswith("/loki/api/v1/query_range")
    assert client.calls[0]["params"]["start"] == "700"
    assert client.calls[0]["params"]["end"] == "1000"


def test_list_app_labels_returns_sorted_labels():
    client = FakeClient(FakeResponse({"data": ["sophia", "hestia", "athena"]}))

    with patch("loki_client.httpx.AsyncClient", return_value=client):
        result = asyncio.run(list_app_labels())

    assert result == ["athena", "hestia", "sophia"]
    assert client.calls[0]["url"].endswith("/loki/api/v1/label/app/values")
