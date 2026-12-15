from unittest.mock import AsyncMock, MagicMock, patch

import httpx


class _Client:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.request_args = None
        self.request_kwargs = None

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def request(self, *args, **kwargs):
        self.request_args = args
        self.request_kwargs = kwargs
        if self.error:
            raise self.error
        return self.response


def test_rag_proxy_forwards_request(client, admin_headers, monkeypatch):
    from config import settings

    response = MagicMock(
        status_code=201,
        content=b'{"ok":true}',
        headers={"content-type": "application/json"},
    )
    upstream = _Client(response=response)
    monkeypatch.setattr(settings, "rag_svc_url", "http://rag.test:8000")
    with patch("rag_proxy.httpx.AsyncClient", return_value=upstream):
        result = client.post(
            "/rag/answer?q=one&q=two",
            json={"question": "hello"},
            headers=admin_headers,
        )

    assert result.status_code == 201
    assert result.content == b'{"ok":true}'
    assert upstream.request_args[0] == "POST"
    assert upstream.request_args[1] == "http://rag.test:8000/rag/answer"
    assert upstream.request_kwargs["params"] == [("q", "one"), ("q", "two")]
    assert upstream.request_kwargs["content"] == b'{"question": "hello"}'
    assert upstream.request_kwargs["headers"]["content-type"] == "application/json"


def test_rag_proxy_unavailable_returns_502(client, admin_headers):
    request = httpx.ConnectError(
        "unavailable", request=httpx.Request("GET", "http://rag")
    )
    with patch("rag_proxy.httpx.AsyncClient", return_value=_Client(error=request)):
        result = client.get("/rag/health", headers=admin_headers)
    assert result.status_code == 502
    assert result.json()["detail"] == "rag-orchestrator is unavailable"
