import asyncio
from unittest.mock import AsyncMock, patch

from chat_store import APP_PARTITION, get_thread, list_threads, save_thread


class FakeResponse:
    def __init__(self, status_code, json_data=None, text=""):
        self.status_code = status_code
        self._json = json_data or {}
        self.text = text

    def json(self):
        return self._json


class FakeClient:
    def __init__(self, response):
        self.response = response
        self.post = AsyncMock(return_value=response)
        self.get = AsyncMock(return_value=response)

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return None


def test_list_threads_filters_case_insensitively_and_sorts_desc():
    items = [
        {
            "id": "older",
            "question": "Other question",
            "answer": "foo answer",
            "sources": [],
            "created_at": "2026-01-01T00:00:00+00:00",
        },
        {
            "id": "newer",
            "question": "Question about FOO",
            "answer": "Answer",
            "sources": [],
            "created_at": "2026-01-02T00:00:00+00:00",
        },
        {
            "id": "ignored",
            "question": "Unrelated",
            "answer": "No match",
            "sources": [],
            "created_at": "2026-01-03T00:00:00+00:00",
        },
    ]
    client = FakeClient(FakeResponse(200, {"items": items}))

    with patch("chat_store.httpx.AsyncClient", return_value=client):
        result = asyncio.run(list_threads("foo"))

    assert [item["id"] for item in result] == ["newer", "older"]


def test_get_thread_returns_item():
    client = FakeClient(FakeResponse(200, {"item": {"id": "abc", "question": "Hi"}}))

    with patch("chat_store.httpx.AsyncClient", return_value=client):
        result = asyncio.run(get_thread("abc"))

    assert result == {"id": "abc", "question": "Hi"}
    client.get.assert_awaited_once()
    assert client.get.call_args.kwargs["params"] == {"id": "abc"}


def test_save_thread_posts_chat_item():
    client = FakeClient(FakeResponse(200))

    with patch("chat_store.httpx.AsyncClient", return_value=client):
        item = asyncio.run(save_thread("Question", "Answer", [{"id": "doc", "title": "Doc"}]))

    sent = client.post.call_args.kwargs["json"]
    assert sent["app"] == APP_PARTITION
    assert sent["id"] == item["id"]
    assert len(sent["id"]) == 12
    assert sent["question"] == "Question"
    assert sent["answer"] == "Answer"
    assert sent["sources"] == [{"id": "doc", "title": "Doc"}]
