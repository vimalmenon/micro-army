import asyncio
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from unittest.mock import patch

import clio_client
import httpx
import pytest


@contextmanager
def patch_client(handler: Callable[[httpx.Request], httpx.Response]) -> Iterator[None]:
    real_async_client = httpx.AsyncClient

    def make_client(*args, **kwargs) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_async_client(*args, **kwargs)

    with patch("clio_client.httpx.AsyncClient", side_effect=make_client):
        yield


def test_get_item_returns_none_for_non_200() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"detail": "err"})

    with patch_client(handler):
        assert asyncio.run(clio_client.get_item("app", "id")) is None


def test_get_item_returns_none_when_request_raises() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    with patch_client(handler):
        assert asyncio.run(clio_client.get_item("app", "id")) is None


def test_put_item_raises_for_non_200() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"detail": "err"})

    with patch_client(handler), pytest.raises(RuntimeError, match="returned 500"):
        asyncio.run(clio_client.put_item("app", "id"))


def test_put_item_raises_when_request_raises() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    with patch_client(handler), pytest.raises(RuntimeError, match="put item failed"):
        asyncio.run(clio_client.put_item("app", "id"))


def test_query_items_returns_empty_list_for_non_200() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"detail": "err"})

    with patch_client(handler):
        assert asyncio.run(clio_client.query_items("app")) == []


def test_query_items_returns_empty_list_when_request_raises() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    with patch_client(handler):
        assert asyncio.run(clio_client.query_items("app")) == []
