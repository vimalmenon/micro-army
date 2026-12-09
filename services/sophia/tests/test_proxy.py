import gzip

import httpx
import pytest
from fastapi.testclient import TestClient

from src.main import _client, app


@pytest.fixture
def proxy_client():
    clients = []

    def make_client(handler):
        upstream = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        app.dependency_overrides[_client] = lambda: upstream
        client = TestClient(app)
        clients.append(client)
        return client

    yield make_client
    app.dependency_overrides.clear()
    for client in clients:
        client.close()


def test_forwards_request_and_preserves_upstream_response(proxy_client):
    seen = []
    compressed = gzip.compress(b'{"detail":"forbidden"}')

    def handler(request):
        seen.append(request)
        return httpx.Response(
            403,
            stream=httpx.ByteStream(compressed),
            headers={"content-encoding": "gzip", "content-type": "application/json"},
        )

    client = proxy_client(handler)
    response = client.post(
        "/po/wiki?tag=one&tag=two",
        content=b'{"title":"test"}',
        headers={
            "authorization": "Bearer token",
            "content-type": "application/json",
            "connection": "keep-alive, x-hop",
            "x-hop": "remove",
        },
    )

    assert response.status_code == 403
    assert response.json() == {"detail": "forbidden"}
    assert seen[0].url.raw_path == b"/po/wiki?tag=one&tag=two"
    assert seen[0].headers["authorization"] == "Bearer token"
    assert seen[0].headers["host"] == "testserver"
    assert "x-hop" not in seen[0].headers
    assert seen[0].content == b'{"title":"test"}'


def test_does_not_expose_other_hestia_routes(proxy_client):
    client = proxy_client(lambda request: pytest.fail("unexpected request to Hestia"))
    assert client.get("/messages").status_code == 404


def test_unavailable_hestia_returns_502(proxy_client):
    def handler(request):
        raise httpx.ConnectError("unavailable", request=request)

    client = proxy_client(handler)
    response = client.post("/ask", json={"question": "hello"})
    assert response.status_code == 502
    assert response.json()["detail"] == "Hestia is unavailable"
