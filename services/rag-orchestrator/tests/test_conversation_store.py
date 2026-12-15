import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import conversation_store
import pytest


def test_append_new_and_existing_document():
    with (
        patch("conversation_store._get", new=AsyncMock(return_value=None)),
        patch("conversation_store._put", new=AsyncMock(return_value={})),
    ):
        turn = asyncio.run(conversation_store.append_turn("q", "a", []))
    assert turn["conversation_id"] and len(turn["id"]) == 12
    assert conversation_store.CONVERSATIONS_APP == "rag-conversations"
    document = {"id": "c1", "turns": [{"id": "old", "created_at": "1"}]}
    put = AsyncMock(return_value={})
    with (
        patch("conversation_store._get", new=AsyncMock(return_value=document)),
        patch("conversation_store._put", new=put),
    ):
        asyncio.run(conversation_store.append_turn("q2", "a2", [], "c1"))
    assert len(put.await_args.args[0]["turns"]) == 2


def test_get_list_threads_and_thread():
    docs = [
        {
            "id": "c1",
            "created_at": "2025-01-01",
            "updated_at": "2025-01-02",
            "turns": [
                {
                    "id": "t1",
                    "question": "old",
                    "answer": "a",
                    "sources": [],
                    "created_at": "2025-01-01",
                },
                {
                    "id": "t2",
                    "question": "Find Foo",
                    "answer": "b",
                    "sources": [],
                    "created_at": "2025-01-02",
                },
            ],
        }
    ]
    with (
        patch("conversation_store._get", new=AsyncMock(return_value=docs[0])),
        patch("conversation_store._scan", new=AsyncMock(return_value=docs)),
    ):
        assert asyncio.run(conversation_store.get_conversation("c1"))[0]["id"] == "t1"
        assert (
            asyncio.run(conversation_store.list_conversations())[0]["turn_count"] == 2
        )
        assert [
            x["id"] for x in asyncio.run(conversation_store.list_threads("foo"))
        ] == ["t2"]
        assert asyncio.run(conversation_store.get_thread("t1"))["id"] == "t1"
        assert asyncio.run(conversation_store.get_thread("missing")) is None
    with patch(
        "conversation_store._get",
        new=AsyncMock(side_effect=conversation_store.UpstreamError("x")),
    ):
        assert asyncio.run(conversation_store.get_conversation("c1")) == []


def _http_patch(status, data, method="post"):
    resp = MagicMock(status_code=status, text="error")
    resp.json.return_value = data
    client = MagicMock()
    setattr(client, method, AsyncMock(return_value=resp))
    cm = MagicMock()
    cm.__aenter__ = AsyncMock(return_value=client)
    cm.__aexit__ = AsyncMock(return_value=False)
    return patch("conversation_store.httpx.AsyncClient", return_value=cm)


def test_http_helpers_errors_and_success():
    with _http_patch(500, {}):
        with pytest.raises(conversation_store.UpstreamError):
            asyncio.run(conversation_store._put({"id": "x"}))
        with pytest.raises(conversation_store.UpstreamError):
            asyncio.run(conversation_store._scan())
    with _http_patch(404, {}, method="get"):
        assert asyncio.run(conversation_store._get("missing")) is None
