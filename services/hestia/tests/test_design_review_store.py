"""Tests for design_review_store.py (Clio-backed design review persistence)."""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from athena_client import UpstreamError
from design_review_store import (
    APP_PARTITION,
    create_review,
    delete_review,
    get_history,
    get_review,
    list_reviews,
    update_review,
)


class _Resp:
    def __init__(self, status_code, json_data=None, text=""):
        self.status_code = status_code
        self._json = json_data or {}
        self.text = text

    def json(self):
        return self._json


def _review(**overrides):
    item = {
        "app": APP_PARTITION,
        "id": "abc",
        "title": "Architecture",
        "target": "service",
        "status": "proposed",
        "decision": "defer",
        "rationale": "Needs more data",
        "author": "Alice",
        "version": 1,
        "versions": [
            {
                "version": 1,
                "decision": "defer",
                "rationale": "Needs more data",
                "author": "Alice",
                "created_at": "2026-01-01T00:00:00+00:00",
            }
        ],
        "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    }
    item.update(overrides)
    return item


class TestCreateReview:
    def test_creates_review_with_initial_version(self):
        mock_post = AsyncMock(return_value=_Resp(200))
        with patch("design_review_store.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.post = mock_post
            item = asyncio.run(create_review("Architecture"))

        assert item["title"] == "Architecture"
        assert item["version"] == 1
        assert len(item["versions"]) == 1
        assert item["versions"][0]["version"] == 1
        assert item["id"]
        assert mock_post.call_args.kwargs["json"]["app"] == APP_PARTITION

    def test_rejects_empty_title(self):
        with pytest.raises(ValueError, match="title is required"):
            asyncio.run(create_review(" "))

    def test_passes_through_optional_fields(self):
        mock_post = AsyncMock(return_value=_Resp(200))
        with patch("design_review_store.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.post = mock_post
            item = asyncio.run(
                create_review(
                    "Architecture",
                    target="service",
                    decision="approve",
                    rationale="Looks good",
                    author="Alice",
                )
            )

        assert item["target"] == "service"
        assert item["decision"] == "approve"
        assert item["rationale"] == "Looks good"
        assert item["author"] == "Alice"
        assert item["versions"][0]["decision"] == "approve"


class TestGetReview:
    def test_returns_item(self):
        item = _review()
        mock_get = AsyncMock(return_value=_Resp(200, {"item": item}))
        with patch("design_review_store.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.get = mock_get
            result = asyncio.run(get_review("abc"))

        assert result == item

    def test_returns_none_on_not_found(self):
        mock_get = AsyncMock(return_value=_Resp(404))
        with patch("design_review_store.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.get = mock_get
            assert asyncio.run(get_review("nope")) is None

    def test_raises_on_upstream_error(self):
        mock_get = AsyncMock(return_value=_Resp(500, text="failure"))
        with patch("design_review_store.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.get = mock_get
            with pytest.raises(UpstreamError):
                asyncio.run(get_review("abc"))


class TestListReviews:
    def test_returns_items_sorted_by_updated_at(self):
        items = [
            _review(id="old", updated_at="2026-01-01T00:00:00+00:00"),
            _review(id="new", updated_at="2026-02-01T00:00:00+00:00"),
        ]
        mock_post = AsyncMock(return_value=_Resp(200, {"items": items}))
        with patch("design_review_store.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.post = mock_post
            result = asyncio.run(list_reviews())

        assert [item["id"] for item in result] == ["new", "old"]

    def test_raises_on_upstream_error(self):
        mock_post = AsyncMock(return_value=_Resp(500, text="failure"))
        with patch("design_review_store.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.post = mock_post
            with pytest.raises(UpstreamError):
                asyncio.run(list_reviews())


class TestUpdateReview:
    def test_decision_creates_new_version(self):
        existing = _review()
        mock_get = AsyncMock(return_value=existing)
        mock_post = AsyncMock(return_value=_Resp(200))
        with (
            patch("design_review_store.get_review", new=mock_get),
            patch("design_review_store.httpx.AsyncClient") as cls,
        ):
            cls.return_value.__aenter__.return_value.post = mock_post
            item = asyncio.run(update_review("abc", decision="approve"))

        assert item["version"] == 2
        assert len(item["versions"]) == 2
        assert item["decision"] == "approve"
        assert item["versions"][-1]["decision"] == "approve"

    def test_decision_handles_string_version_from_clio(self):
        existing = _review(
            version="1",
            versions=[
                {
                    "version": "1",
                    "decision": "orig",
                    "rationale": "",
                    "author": "",
                    "created_at": "x",
                }
            ],
        )
        mock_get = AsyncMock(return_value=existing)
        mock_post = AsyncMock(return_value=_Resp(200))
        with (
            patch("design_review_store.get_review", new=mock_get),
            patch("design_review_store.httpx.AsyncClient") as cls,
        ):
            cls.return_value.__aenter__.return_value.post = mock_post
            item = asyncio.run(update_review("abc", decision="new decision"))

        assert item["version"] == 2
        assert len(item["versions"]) == 2
        assert item["decision"] == "new decision"

    def test_author_only_does_not_create_new_version(self):
        existing = _review()
        mock_get = AsyncMock(return_value=existing)
        mock_post = AsyncMock(return_value=_Resp(200))
        with (
            patch("design_review_store.get_review", new=mock_get),
            patch("design_review_store.httpx.AsyncClient") as cls,
        ):
            cls.return_value.__aenter__.return_value.post = mock_post
            item = asyncio.run(update_review("abc", author="Bob"))

        assert item["author"] == "Bob"
        assert item["version"] == 1
        assert len(item["versions"]) == 1

    def test_raises_when_review_is_missing(self):
        with patch(
            "design_review_store.get_review",
            new=AsyncMock(return_value=None),
        ):
            with pytest.raises(UpstreamError):
                asyncio.run(update_review("nope", decision="approve"))


class TestGetHistory:
    def test_returns_versions(self):
        item = _review()
        mock_get = AsyncMock(return_value=_Resp(200, {"item": item}))
        with patch("design_review_store.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.get = mock_get
            result = asyncio.run(get_history("abc"))

        assert result == item["versions"]

    def test_returns_none_when_review_is_missing(self):
        mock_get = AsyncMock(return_value=_Resp(404))
        with patch("design_review_store.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.get = mock_get
            assert asyncio.run(get_history("nope")) is None


class TestDeleteReview:
    def test_returns_true(self):
        mock_delete = AsyncMock(return_value=_Resp(200))
        with patch("design_review_store.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.delete = mock_delete
            assert asyncio.run(delete_review("abc")) is True

    def test_returns_false_on_not_found(self):
        mock_delete = AsyncMock(return_value=_Resp(404))
        with patch("design_review_store.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.delete = mock_delete
            assert asyncio.run(delete_review("abc")) is False

    def test_raises_on_upstream_error(self):
        mock_delete = AsyncMock(return_value=_Resp(500, text="failure"))
        with patch("design_review_store.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.delete = mock_delete
            with pytest.raises(UpstreamError):
                asyncio.run(delete_review("abc"))
