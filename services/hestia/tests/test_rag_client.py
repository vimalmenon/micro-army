import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import rag_client
from athena_client import UpstreamError


def _response(status=200, data=None):
    response = MagicMock()
    response.status_code = status
    response.json.return_value = data or {}
    return response


def _client(response):
    client = MagicMock()
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=None)
    client.request = AsyncMock(return_value=response)
    return client


def test_answer_and_ask():
    response = _response(200, {"answer": "a", "sources": [], "actions": []})
    with patch(
        "rag_client.httpx.AsyncClient", return_value=_client(response)
    ) as factory:
        assert asyncio.run(rag_client.answer("q")) == response.json.return_value
        assert (
            asyncio.run(rag_client.ask({"question": "q"})) == response.json.return_value
        )
    assert factory.return_value.request.await_count == 2


def test_ask_logs_and_list_threads():
    response = _response(200, {"answer": "a", "sources": [], "threads": [{"id": "1"}]})
    client = _client(response)
    with patch("rag_client.httpx.AsyncClient", return_value=client):
        assert asyncio.run(rag_client.ask_logs("q"))["answer"] == "a"
        assert asyncio.run(rag_client.list_threads()) == [{"id": "1"}]
        assert asyncio.run(rag_client.list_threads("needle")) == [{"id": "1"}]
    assert client.request.await_args_list[-1].kwargs["params"] == {"q": "needle"}


def test_threads_and_conversations_404_return_empty():
    response = _response(404)
    with patch("rag_client.httpx.AsyncClient", return_value=_client(response)):
        assert asyncio.run(rag_client.get_thread("a/b")) is None
        assert asyncio.run(rag_client.get_conversation("c1")) == []


def test_get_thread_returns_thread():
    response = _response(200, {"thread": {"id": "t1"}})
    with patch("rag_client.httpx.AsyncClient", return_value=_client(response)):
        assert asyncio.run(rag_client.get_thread("a/b")) == {"id": "t1"}


def test_conversation_and_generation_operations():
    response = _response(
        200,
        {
            "conversations": [{"conversation_id": "c1"}],
            "turns": [{"id": "t1"}],
            "turn": {"id": "t1"},
            "text": "generated",
        },
    )
    client = _client(response)
    with patch("rag_client.httpx.AsyncClient", return_value=client):
        assert asyncio.run(rag_client.list_conversations()) == [
            {"conversation_id": "c1"}
        ]
        assert asyncio.run(rag_client.get_conversation("c1")) == [{"id": "t1"}]
        assert asyncio.run(rag_client.append_turn("q", "a", [])) == {"id": "t1"}
        assert asyncio.run(rag_client.generate_text("p")) == "generated"
        assert asyncio.run(rag_client.generate("q", "c")) == "generated"


def test_non_200_raises_upstream_error():
    response = _response(503)
    with patch("rag_client.httpx.AsyncClient", return_value=_client(response)):
        with pytest.raises(UpstreamError, match="503"):
            asyncio.run(rag_client.ask_logs("q"))
        with pytest.raises(UpstreamError, match="503"):
            asyncio.run(rag_client.generate_text("p"))


def test_query_calls_query_endpoint():
    response = _response(200, {"answer": "a", "sources": [], "actions": []})
    client = _client(response)
    with patch("rag_client.httpx.AsyncClient", return_value=client):
        result = asyncio.run(rag_client.query("q", history=[]))
    assert result == response.json.return_value
    assert client.request.await_args.args == (
        "POST",
        "http://rag-orchestrator.microservices.svc.cluster.local:8000/query",
    )


def test_disabled_feature_flag_short_circuits(monkeypatch):
    from config import settings

    monkeypatch.setattr(settings, "rag_orchestrator_enabled", False)
    with patch("rag_client.httpx.AsyncClient") as factory:
        with pytest.raises(UpstreamError, match="feature flag"):
            asyncio.run(rag_client.query("q"))
        with pytest.raises(UpstreamError, match="feature flag"):
            asyncio.run(rag_client.generate_text("p"))
    factory.assert_not_called()
