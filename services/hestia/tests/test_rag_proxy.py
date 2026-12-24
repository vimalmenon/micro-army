import inspect
from unittest.mock import AsyncMock, MagicMock, patch

import auth.dependencies
import httpx
import rag_proxy
from auth.dependencies import require_admin, require_admin_strict
from fastapi.routing import APIRoute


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


def test_rag_proxy_disabled_feature_flag_returns_503(
    client, admin_headers, monkeypatch
):
    from config import settings

    monkeypatch.setattr(settings, "rag_orchestrator_enabled", False)
    with patch("rag_proxy.httpx.AsyncClient") as factory:
        result = client.get("/rag/health", headers=admin_headers)
    assert result.status_code == 503
    assert "feature flag" in result.json()["detail"]
    factory.assert_not_called()


def test_integration_upstream_disabled_flag_fails_soft(monkeypatch):
    import asyncio
    from config import settings

    monkeypatch.setattr(settings, "rag_orchestrator_enabled", False)
    with patch("rag_proxy.httpx.AsyncClient") as factory:
        result = asyncio.run(rag_proxy.test_integration_upstream("int-1"))
    assert result["success"] is False
    assert "feature flag" in result["message"]
    factory.assert_not_called()


def _route_for_method(method):
    matches = [
        route
        for route in rag_proxy.router.routes
        if isinstance(route, APIRoute)
        and route.path == "/rag/{path:path}"
        and method in route.methods
    ]
    assert len(matches) == 1
    return matches[0]


def _dependency_calls(route):
    return [dep.call for dep in route.dependant.dependencies]


def test_rag_proxy_imports_require_admin_strict():
    assert rag_proxy.require_admin_strict is auth.dependencies.require_admin_strict
    assert rag_proxy.require_admin is auth.dependencies.require_admin
    assert inspect.iscoroutinefunction(rag_proxy.proxy_rag)
    assert inspect.iscoroutinefunction(rag_proxy.proxy_rag_mutate)


def test_non_destructive_rag_methods_use_require_admin():
    for method in ("GET", "HEAD", "OPTIONS"):
        route = _route_for_method(method)
        calls = _dependency_calls(route)
        assert require_admin in calls
        assert require_admin_strict not in calls


def test_destructive_rag_methods_use_require_admin_strict():
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        route = _route_for_method(method)
        calls = _dependency_calls(route)
        assert require_admin_strict in calls
        assert require_admin not in calls


def test_rag_proxy_read_allowed_under_dev_bypass(
    client, dev_bypass_active, monkeypatch
):
    from config import settings

    response = MagicMock(
        status_code=200,
        content=b'{"ok":true}',
        headers={"content-type": "application/json"},
    )
    upstream = _Client(response=response)
    monkeypatch.setattr(settings, "rag_svc_url", "http://rag.test:8000")
    with patch("rag_proxy.httpx.AsyncClient", return_value=upstream):
        result = client.get("/rag/health")

    assert result.status_code == 200
    assert result.content == b'{"ok":true}'


def test_rag_proxy_write_denied_under_dev_bypass(client, dev_bypass_active):
    with patch("rag_proxy.httpx.AsyncClient") as async_client:
        result = client.post("/rag/answer", json={"question": "hello"})

    assert result.status_code == 403
    assert "dev-mode bypass" in result.json()["detail"].lower()
    async_client.assert_not_called()
