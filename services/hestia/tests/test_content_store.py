"""Tests for content_store.py (Clio-backed content persistence)."""

import asyncio
from unittest.mock import AsyncMock, patch

from content_store import APP_PARTITION, create_item, delete_item, get_item, list_items, update_item


class _Resp:
    def __init__(self, status_code, json_data=None, text=""):
        self.status_code = status_code
        self._json = json_data or {}
        self.text = text

    def json(self):
        return self._json


class TestCreateItem:
    def test_creates_idea(self):
        mock_post = AsyncMock(return_value=_Resp(200))
        with patch("content_store.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.post = mock_post
            item = asyncio.run(create_item("blog", "Topic", "an angle"))
        assert item["kind"] == "blog"
        assert item["phase"] == "idea"
        assert item["topic"] == "Topic"
        assert item["angle"] == "an angle"
        sent = mock_post.call_args.kwargs["json"]
        assert sent["app"] == APP_PARTITION
        assert sent["id"] == item["id"]

    def test_idea_validates_as_content_item(self):
        from sophia_models import ContentItem

        mock_post = AsyncMock(return_value=_Resp(200))
        with patch("content_store.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.post = mock_post
            item = asyncio.run(create_item("script", "Topic", ""))
        model = ContentItem(**item)
        assert model.outline == []
        assert model.sources == []


class TestContentItemModel:
    def test_none_list_fields_coerce_to_empty(self):
        from sophia_models import ContentItem

        item = ContentItem(
            id="x", kind="script", phase="idea", topic="t",
            outline=None, sources=None,
        )
        assert item.outline == []
        assert item.sources == []


class TestGetItem:
    def test_found(self):
        mock_get = AsyncMock(return_value=_Resp(200, {"item": {"id": "abc", "phase": "idea"}}))
        with patch("content_store.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.get = mock_get
            item = asyncio.run(get_item("abc"))
        assert item["phase"] == "idea"

    def test_not_found(self):
        mock_get = AsyncMock(return_value=_Resp(404))
        with patch("content_store.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.get = mock_get
            assert asyncio.run(get_item("nope")) is None


class TestListItems:
    def test_filters_kind_and_phase(self):
        items = [
            {"id": "1", "kind": "blog", "phase": "idea", "updated_at": "2026-01-02"},
            {"id": "2", "kind": "script", "phase": "idea", "updated_at": "2026-01-03"},
            {"id": "3", "kind": "blog", "phase": "done", "updated_at": "2026-01-01"},
        ]
        mock_post = AsyncMock(return_value=_Resp(200, {"items": items}))
        with patch("content_store.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.post = mock_post
            blogs = asyncio.run(list_items(kind="blog"))
            ideas = asyncio.run(list_items(phase="idea"))
        assert [i["id"] for i in blogs] == ["1", "3"]
        assert [i["id"] for i in ideas] == ["2", "1"]


class TestUpdateItem:
    def test_updates_phase(self):
        mock_get = AsyncMock(return_value=_Resp(200, {"item": {"id": "abc", "phase": "idea", "topic": "T"}}))
        mock_post = AsyncMock(return_value=_Resp(200))
        with patch("content_store.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.get = mock_get
            cls.return_value.__aenter__.return_value.post = mock_post
            item = asyncio.run(update_item("abc", phase="research"))
        assert item["phase"] == "research"
        assert mock_post.call_args.kwargs["json"]["phase"] == "research"


class TestDeleteItem:
    def test_returns_true(self):
        mock_delete = AsyncMock(return_value=_Resp(200))
        with patch("content_store.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.delete = mock_delete
            assert asyncio.run(delete_item("abc")) is True
