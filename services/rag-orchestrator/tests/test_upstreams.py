import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import athena_client
import loki_client
import pytest
from logql import build_logql


def _response(status, data):
    response = MagicMock(status_code=status, text="error")
    response.json.return_value = data
    return response


def _client(response, method="get"):
    client = MagicMock()
    setattr(client, method, AsyncMock(return_value=response))
    cm = MagicMock()
    cm.__aenter__ = AsyncMock(return_value=client)
    cm.__aexit__ = AsyncMock(return_value=False)
    return cm


def test_athena_client_success_and_errors():
    with patch(
        "athena_client.httpx.AsyncClient",
        return_value=_client(_response(200, {"articles": [{"id": "a"}]})),
    ):
        assert asyncio.run(athena_client.list_articles()) == [{"id": "a"}]
        assert asyncio.run(athena_client.search_articles("a b", 1)) == [{"id": "a"}]
        assert asyncio.run(athena_client.get_article("a")) == {
            "articles": [{"id": "a"}]
        }
    with patch(
        "athena_client.httpx.AsyncClient",
        return_value=_client(_response(500, {})),
    ):
        with pytest.raises(athena_client.UpstreamError):
            asyncio.run(athena_client.list_articles())


def test_loki_query_and_fail_soft_helpers():
    data = {
        "data": {
            "result": [{"stream": {"app": "x"}, "values": [["2", "b"], ["1", "a"]]}]
        }
    }
    with patch(
        "loki_client.httpx.AsyncClient",
        return_value=_client(_response(200, data)),
    ):
        assert asyncio.run(loki_client.query_logs("{}", 2)) == ["b", "a"]
        entries = asyncio.run(loki_client.query_log_entries("{}", 2, since_minutes=1))
        assert [x["line"] for x in entries] == ["a", "b"]
        assert asyncio.run(loki_client.list_app_labels()) == []
    with patch(
        "loki_client.httpx.AsyncClient",
        return_value=_client(_response(500, {})),
    ):
        assert asyncio.run(loki_client.query_log_entries("{}", 1)) == []
        assert asyncio.run(loki_client.list_app_labels()) == []


def test_logql_variants():
    assert 'app="pythia-api"' in build_logql("pythia errors")
    assert "error" in build_logql("show errors")
    assert build_logql("show services") == '{namespace="microservices"}'
