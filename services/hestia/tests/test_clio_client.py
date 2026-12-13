"""Tests for the Clio wiki write client."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from athena_client import UpstreamError
from clio_client import put_wiki_article, update_wiki_article


class TestUpdateWikiArticle:
    def test_read_modify_write_preserves_existing_fields(self):
        existing = {
            "app": "wiki",
            "id": "a1",
            "title": "Old",
            "content": "Old content",
            "tags": ["old"],
            "created_at": "2026-01-01T00:00:00+00:00",
            "files": ["doc.md"],
            "author": "elara",
        }
        saved = {**existing, "title": "New", "content": "New content", "tags": ["new"]}
        with patch("clio_client.get_item", new=AsyncMock(return_value=existing)), patch(
            "clio_client.put_item", new=AsyncMock(return_value=saved)
        ) as put_mock:
            result = asyncio.run(
                update_wiki_article("a1", " New ", " New content ", ["new"])
            )

        assert result == saved
        fields = put_mock.await_args.kwargs
        assert fields["created_at"] == existing["created_at"]
        assert fields["files"] == existing["files"]
        assert fields["author"] == existing["author"]
        assert fields["title"] == "New"
        assert fields["content"] == "New content"
        assert fields["tags"] == ["new"]

    def test_not_found_raises(self):
        with patch("clio_client.get_item", new=AsyncMock(return_value=None)):
            with pytest.raises(UpstreamError):
                asyncio.run(update_wiki_article("missing", title="New"))


class TestPutWikiArticle:
    def test_posts_article_to_clio(self):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"item": {"app": "wiki", "id": "product/roadmap"}}

        with patch("clio_client.httpx.AsyncClient") as mock_client:
            mock_client.return_value.__aenter__.return_value.post = AsyncMock(
                return_value=mock_resp
            )
            result = asyncio.run(
                put_wiki_article("product/roadmap", "Roadmap", "content", ["po"])
            )

        assert result["app"] == "wiki"
        assert result["id"] == "product/roadmap"

    def test_item_includes_app_and_id(self):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {}
        captured = {}

        with patch("clio_client.httpx.AsyncClient") as mock_client:
            post_mock = AsyncMock(return_value=mock_resp)
            mock_client.return_value.__aenter__.return_value.post = post_mock

            async def _capture():
                # call and inspect the payload the client sent
                await put_wiki_article("product/roadmap", "Roadmap", "body")
                captured["url"], captured["json"] = (
                    post_mock.call_args[0][0],
                    post_mock.call_args.kwargs["json"],
                )

            asyncio.run(_capture())

        assert captured["url"].endswith("/vimal/item")
        assert captured["json"]["app"] == "wiki"
        assert captured["json"]["id"] == "product/roadmap"

    def test_non_200_raises(self):
        mock_resp = MagicMock()
        mock_resp.status_code = 500
        mock_resp.text = "boom"

        with patch("clio_client.httpx.AsyncClient") as mock_client:
            mock_client.return_value.__aenter__.return_value.post = AsyncMock(
                return_value=mock_resp
            )
            with pytest.raises(UpstreamError):
                asyncio.run(put_wiki_article("x", "y", "z"))
