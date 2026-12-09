"""Tests for the Clio wiki write client."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from athena_client import UpstreamError
from clio_client import put_wiki_article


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
                captured["url"], captured["json"] = post_mock.call_args[0][0], post_mock.call_args.kwargs["json"]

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
