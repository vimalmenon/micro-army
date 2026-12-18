import asyncio
import inspect
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from proxy import build_proxy_headers, proxy
from registry import Upstream

from shared.correlation import CorrelationIdMiddleware


def _request(*, body=b"", query=b"", path="items", headers=None):
    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    scope = {
        "type": "http",
        "method": "POST",
        "scheme": "http",
        "path": f"/v1/clio/{path}",
        "raw_path": f"/v1/clio/{path}".encode(),
        "query_string": query,
        "headers": headers or [(b"x-request-id", b"req-1")],
        "path_params": {"upstream": "clio", "path": path},
        "server": ("test", 80),
        "client": ("testclient", 123),
    }
    return Request(scope, receive)


@pytest.fixture
def upstream():
    return Upstream(
        name="clio", base_url="http://clio.test/", timeout=12.0, auth="none"
    )


@pytest.fixture
def probe_client():
    app = FastAPI()
    app.add_middleware(CorrelationIdMiddleware)

    @app.get("/probe")
    def probe(request: Request) -> JSONResponse:
        return JSONResponse(build_proxy_headers(request))

    with TestClient(app) as client:
        yield client


def test_build_proxy_headers_is_typed_and_documented():
    signature = inspect.signature(build_proxy_headers)
    assert signature.return_annotation is not inspect.Signature.empty
    assert signature.parameters["request"].annotation is not inspect.Parameter.empty
    assert build_proxy_headers.__doc__


def test_build_proxy_headers_copies_incoming_x_request_id_without_generating_new():
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": [
                (b"x-request-id", b"incoming-123"),
                (b"x-custom", b"value"),
                (b"host", b"example"),
                (b"authorization", b"Bearer secret"),
                (b"cookie", b"a=b"),
            ],
        }
    )

    headers = build_proxy_headers(request)

    assert headers["X-Request-ID"] == "incoming-123"
    assert [key for key in headers if key.lower() == "x-request-id"] == ["X-Request-ID"]
    assert headers["x-custom"] == "value"
    assert {"host", "authorization", "cookie"}.isdisjoint(
        key.lower() for key in headers
    )


def test_build_proxy_headers_omits_request_id_without_middleware_or_incoming_id():
    request = Request({"type": "http", "method": "GET", "path": "/", "headers": []})

    assert build_proxy_headers(request) == {}


def test_build_proxy_headers_reuses_middleware_request_id_on_route(probe_client):
    response = probe_client.get("/probe", headers={"X-Request-ID": "middleware-456"})

    assert response.status_code == 200
    forwarded = response.json()
    assert (
        forwarded["X-Request-ID"]
        == response.headers["X-Request-ID"]
        == "middleware-456"
    )
    assert [key for key in forwarded if key.lower() == "x-request-id"] == [
        "X-Request-ID"
    ]


def test_build_proxy_headers_uses_middleware_generated_id_when_incoming_missing(
    probe_client,
):
    response = probe_client.get("/probe")

    assert response.status_code == 200
    forwarded = response.json()["X-Request-ID"]
    assert isinstance(forwarded, str)
    assert len(forwarded) > 0
    assert forwarded == response.headers["X-Request-ID"]


@pytest.mark.parametrize("incoming", [{}, {"X-Request-ID": "different"}])
def test_build_proxy_headers_prefers_middleware_correlation_id_from_x_correlation_id(
    probe_client,
    incoming,
):
    response = probe_client.get(
        "/probe", headers={**incoming, "X-Correlation-ID": "corr-789"}
    )

    assert response.status_code == 200
    assert (
        response.json()["X-Request-ID"]
        == response.headers["X-Request-ID"]
        == "corr-789"
    )


def test_proxy_forwards_request_with_built_headers_and_returns_filtered_response(
    upstream,
):
    request = AsyncMock(
        return_value=httpx.Response(
            200,
            content=b"ok",
            headers={
                "content-type": "text/plain",
                "x-upstream": "yes",
                "content-length": "99",
                "connection": "keep-alive",
                "transfer-encoding": "chunked",
            },
        )
    )
    client = MagicMock()
    client.return_value.__aenter__.return_value.request = request

    with patch("proxy.httpx.AsyncClient", client) as cls:
        response = asyncio.run(
            proxy(
                upstream,
                _request(
                    body=b'{"a":1}',
                    query=b"x=1",
                    headers=[
                        (b"x-request-id", b"req-1"),
                        (b"authorization", b"Bearer x"),
                        (b"x-custom", b"v"),
                    ],
                ),
            )
        )

    assert response.status_code == 200
    assert response.body == b"ok"
    assert response.headers["content-type"] == "text/plain"
    assert response.headers["x-upstream"] == "yes"
    assert response.headers["content-length"] == "2"
    assert "connection" not in response.headers
    assert "transfer-encoding" not in response.headers
    cls.assert_called_once_with(timeout=12.0)
    request.assert_awaited_once()
    call = request.await_args
    assert call.args == ("POST", "http://clio.test/items?x=1")
    assert call.kwargs["content"] == b'{"a":1}'
    fwd = call.kwargs["headers"]
    assert fwd["X-Request-ID"] == "req-1"
    assert fwd["x-custom"] == "v"
    assert "authorization" not in fwd


def test_proxy_timeout_raises_502_with_timeout_detail(upstream):
    client = MagicMock()
    client.return_value.__aenter__.return_value.request = AsyncMock(
        side_effect=httpx.TimeoutException("slow")
    )
    with patch("proxy.httpx.AsyncClient", client), pytest.raises(HTTPException) as exc:
        asyncio.run(proxy(upstream, _request()))

    assert exc.value.status_code == 502
    assert exc.value.detail == "upstream 'clio' timed out"


def test_proxy_request_error_raises_502_with_unreachable_detail(upstream):
    client = MagicMock()
    client.return_value.__aenter__.return_value.request = AsyncMock(
        side_effect=httpx.ConnectError("down")
    )
    with patch("proxy.httpx.AsyncClient", client), pytest.raises(HTTPException) as exc:
        asyncio.run(proxy(upstream, _request()))

    assert exc.value.status_code == 502
    assert exc.value.detail == "upstream 'clio' unreachable"
