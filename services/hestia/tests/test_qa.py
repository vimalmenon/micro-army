import asyncio
from unittest.mock import AsyncMock, patch

from athena_client import UpstreamError
from qa_store import APP_PARTITION, answer_question, create_question, get_question, list_questions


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


def test_create_question_normalizes_role_and_posts_item():
    client = FakeClient(FakeResponse(200))

    with patch("qa_store.httpx.AsyncClient", return_value=client):
        item = asyncio.run(create_question("Product-Owner", "How should this work?"))

    sent = client.post.call_args.kwargs["json"]
    assert sent["app"] == APP_PARTITION
    assert len(sent["id"]) == 12
    assert sent["role"] == "product-owner"
    assert sent["status"] == "open"
    assert sent["answer"] == ""
    assert sent["answered_at"] is None
    assert item == sent


def test_create_question_rejects_unknown_role_without_put():
    with patch("qa_store._put", new_callable=AsyncMock) as put:
        try:
            asyncio.run(create_question("bogus", "Question"))
        except UpstreamError as exc:
            assert str(exc) == "unknown role bogus"
        else:
            raise AssertionError("create_question did not raise UpstreamError")

    put.assert_not_awaited()


def test_list_questions_returns_newest_first():
    items = [
        {"id": "older", "created_at": "2026-01-01T00:00:00+00:00"},
        {"id": "newer", "created_at": "2026-01-02T00:00:00+00:00"},
    ]
    client = FakeClient(FakeResponse(200, {"items": items}))

    with patch("qa_store.httpx.AsyncClient", return_value=client):
        result = asyncio.run(list_questions())

    assert [item["id"] for item in result] == ["newer", "older"]


def test_get_question_returns_none_on_404():
    client = FakeClient(FakeResponse(404))

    with patch("qa_store.httpx.AsyncClient", return_value=client):
        result = asyncio.run(get_question("missing"))

    assert result is None


def test_answer_question_marks_item_answered():
    base_item = {
        "app": APP_PARTITION,
        "id": "question-id",
        "role": "oracle",
        "question": "What is the answer?",
        "answer": "",
        "status": "open",
        "author": "admin",
        "created_at": "2026-01-01T00:00:00+00:00",
        "answered_at": None,
    }
    client = FakeClient(FakeResponse(200))

    with (
        patch("qa_store.get_question", new=AsyncMock(return_value=base_item)),
        patch("qa_store.httpx.AsyncClient", return_value=client),
    ):
        result = asyncio.run(answer_question("question-id", "the answer"))

    sent = client.post.call_args.kwargs["json"]
    assert sent["status"] == "answered"
    assert sent["answer"] == "the answer"
    assert sent["answered_by"] == "admin"
    assert result == sent
