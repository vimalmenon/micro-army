"""Tests for the Athena (wiki) client."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from athena_client import UpstreamError, get_article, list_articles, search_articles


class TestListArticles:
    def test_list_returns_articles(self):
        payload = {"articles": [{"id": "a1", "title": "T1"}], "count": 1}
        with patch("athena_client.httpx.AsyncClient") as mock_http:
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = payload
            mock_http.return_value.__aenter__.return_value.get = AsyncMock(
                return_value=mock_resp
            )

            result = asyncio.run(list_articles())

        assert result == payload["articles"]

    def test_list_non_200_raises_upstream_error(self):
        with patch("athena_client.httpx.AsyncClient") as mock_http:
            mock_resp = MagicMock()
            mock_resp.status_code = 500
            mock_http.return_value.__aenter__.return_value.get = AsyncMock(
                return_value=mock_resp
            )

            with pytest.raises(UpstreamError):
                asyncio.run(list_articles())


class TestSearchArticles:
    def test_search_returns_articles(self):
        payload = {
            "articles": [{"id": "a1", "title": "T1", "content": "C1", "tags": []}]
        }
        with patch("athena_client.httpx.AsyncClient") as mock_http:
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = payload
            mock_http.return_value.__aenter__.return_value.get = AsyncMock(
                return_value=mock_resp
            )

            result = asyncio.run(search_articles("k8s", limit=3))

        assert result == payload["articles"]

    def test_search_non_200_raises_upstream_error(self):
        with patch("athena_client.httpx.AsyncClient") as mock_http:
            mock_resp = MagicMock()
            mock_resp.status_code = 500
            mock_http.return_value.__aenter__.return_value.get = AsyncMock(
                return_value=mock_resp
            )

            with pytest.raises(UpstreamError):
                asyncio.run(search_articles("k8s", limit=3))


class TestGetArticle:
    def test_get_article_returns_dict(self):
        article = {"id": "a1", "title": "T1", "content": "C1", "tags": []}
        with patch("athena_client.httpx.AsyncClient") as mock_http:
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = article
            mock_http.return_value.__aenter__.return_value.get = AsyncMock(
                return_value=mock_resp
            )

            result = asyncio.run(get_article("a1"))

        assert result == article

    def test_get_article_non_200_raises_upstream_error(self):
        with patch("athena_client.httpx.AsyncClient") as mock_http:
            mock_resp = MagicMock()
            mock_resp.status_code = 404
            mock_http.return_value.__aenter__.return_value.get = AsyncMock(
                return_value=mock_resp
            )

            with pytest.raises(UpstreamError):
                asyncio.run(get_article("missing"))
