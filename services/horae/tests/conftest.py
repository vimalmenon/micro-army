import json
from collections.abc import Generator
from typing import Any
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient
from main import app


class MockClioTransport(httpx.MockTransport):
    """Stateful mock transport for Clio KV operations."""

    def __init__(self) -> None:
        self.store: dict[tuple[str, str], dict] = {}
        self.comments: list[dict] = []
        super().__init__(self._handler)

    def _handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)

        if request.method == "POST" and "/vimal/query" in url:
            body = json.loads(request.content)
            app_name = body["expression_attr_values"][":app"]
            items = [value for (app, _), value in self.store.items() if app == app_name]
            return httpx.Response(200, json={"items": items})

        if (
            request.method == "POST"
            and "/vimal/item/" in url
            and url.split("?")[0].endswith("/comments")
        ):
            path = urlparse(url).path
            parts = path.split("/vimal/item/", 1)[1].split("/")
            app_name, id_ = parts[0], parts[1]
            body = json.loads(request.content)
            comment = {
                "app": app_name,
                "id": id_,
                "body": body.get("body", ""),
                "url": url,
            }
            self.comments.append(comment)
            return httpx.Response(200, json={"comment": comment})

        if request.method == "POST" and "/vimal/item" in url:
            body = json.loads(request.content)
            self.store[(body["app"], body["id"])] = body
            return httpx.Response(200, json={"item": body})

        if request.method == "GET" and "/vimal/item/" in url:
            app_name = urlparse(url).path.split("/vimal/item/", 1)[1]
            query = parse_qs(urlparse(url).query)
            id_ = query.get("id", [None])[0]
            item = self.store.get((app_name, id_))
            if item is None:
                return httpx.Response(404, json={"detail": "not found"})
            return httpx.Response(200, json={"item": item})

        return httpx.Response(404, json={"detail": "not found"})


@pytest.fixture
def mock_clio() -> Generator[MockClioTransport, None, None]:
    """Patch Clio's async HTTP client with the stateful mock transport."""
    transport = MockClioTransport()
    real_async_client = httpx.AsyncClient

    def make_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = transport
        return real_async_client(*args, **kwargs)

    with patch("clio_client.httpx.AsyncClient", side_effect=make_client):
        yield transport


@pytest.fixture
def client(mock_clio: MockClioTransport) -> Generator[TestClient, None, None]:
    """Create a test client whose lifespan seeds the registry."""
    with TestClient(app) as test_client:
        yield test_client
