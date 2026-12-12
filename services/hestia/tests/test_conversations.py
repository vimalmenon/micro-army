import asyncio
from unittest.mock import AsyncMock, patch

import chat_store
import pytest


def test_append_turn_creates_new_conversation():
    with patch("chat_store._put", new_callable=AsyncMock, return_value={}) as put:
        item = asyncio.run(chat_store.append_turn("q", "a", []))

    assert item["conversation_id"]
    assert item["id"]
    assert item["question"] == "q"
    put.assert_awaited_once()
    assert put.call_args.args[0]["app"] == "chat"


def test_append_turn_reuses_conversation_id():
    with patch.object(chat_store, "_put", new=AsyncMock(return_value={})):
        item = asyncio.run(
            chat_store.append_turn("q2", "a2", [], conversation_id="conv123")
        )

    assert item["conversation_id"] == "conv123"


def test_get_conversation_filters_and_sorts():
    items = [
        {"conversation_id": "c1", "created_at": "2025-01-02", "question": "b"},
        {"conversation_id": "c1", "created_at": "2025-01-01", "question": "a"},
        {"conversation_id": "c2", "created_at": "2025-01-03", "question": "x"},
    ]

    with patch("chat_store._scan_all", new_callable=AsyncMock, return_value=items):
        turns = asyncio.run(chat_store.get_conversation("c1"))

    assert len(turns) == 2
    assert [turn["question"] for turn in turns] == ["a", "b"]


def test_get_conversation_fail_soft():
    with patch(
        "chat_store._scan_all",
        new_callable=AsyncMock,
        side_effect=chat_store.UpstreamError("boom"),
    ):
        assert asyncio.run(chat_store.get_conversation("c1")) == []


def test_list_conversations_groups():
    items = [
        {
            "conversation_id": "c1",
            "created_at": "2025-01-01",
            "question": "first q",
        },
        {
            "conversation_id": "c1",
            "created_at": "2025-01-02",
            "question": "second",
        },
        {
            "conversation_id": "c2",
            "created_at": "2025-01-05",
            "question": "other",
        },
        {"question": "orphan"},
    ]

    with patch("chat_store._scan_all", new_callable=AsyncMock, return_value=items):
        convs = get_conversation_list = asyncio.run(chat_store.list_conversations())

    assert len(convs) == 2
    assert convs[0]["conversation_id"] == "c2"

    c1 = next(summary for summary in convs if summary["conversation_id"] == "c1")
    assert c1["turn_count"] == 2
    assert c1["title"] == "first q"
    assert all(summary["conversation_id"] != "" for summary in convs)


from unittest.mock import MagicMock


def _resp(status, data):
    r = MagicMock()
    r.status_code = status
    r.json = lambda: data
    r.text = "err"
    return r


def _patch(status, data, method="post"):
    client = MagicMock()
    setattr(client, method, AsyncMock(return_value=_resp(status, data)))
    cm = MagicMock()
    cm.__aenter__ = AsyncMock(return_value=client)
    cm.__aexit__ = AsyncMock(return_value=False)
    return patch("chat_store.httpx.AsyncClient", return_value=cm)


def test_put_raises_on_non_200():
    with _patch(500, {}):
        with pytest.raises(chat_store.UpstreamError):
            asyncio.run(chat_store._put({"app": "chat", "id": "x"}))


def test_put_returns_item_on_200():
    with _patch(200, {"item": {"id": "x", "app": "chat"}}):
        got = asyncio.run(chat_store._put({"app": "chat", "id": "x"}))
    assert got["id"] == "x"


def test_scan_all_returns_items():
    with _patch(200, {"items": [{"a": 1}]}):
        assert asyncio.run(chat_store._scan_all()) == [{"a": 1}]


def test_scan_all_raises_on_non_200():
    with _patch(500, {}):
        with pytest.raises(chat_store.UpstreamError):
            asyncio.run(chat_store._scan_all())


def test_get_thread_returns_none_on_404():
    with _patch(404, {}, method="get"):
        assert asyncio.run(chat_store.get_thread("nope")) is None
