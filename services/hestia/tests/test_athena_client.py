"""Tests for the Athena (wiki) client."""

import asyncio
import logging
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from athena_client import (
    UpstreamError,
    get_article,
    list_articles,
    list_knowledge,
    publish_knowledge,
    search_articles,
)
from athena_models import (
    KnowledgeArticle,
    KnowledgeArticleRequest,
    KnowledgeArticleResponse,
    KnowledgeList,
    KnowledgeListResponse,
    PublishKnowledgeRequest,
    PublishKnowledgeResponse,
)
from config import settings
from pydantic import ValidationError

from shared.correlation import correlation_headers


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

    def test_get_article_non_200_returns_empty_article(self):
        with patch("athena_client.httpx.AsyncClient") as mock_http:
            mock_resp = MagicMock()
            mock_resp.status_code = 404
            mock_resp.text = "not found"
            mock_http.return_value.__aenter__.return_value.get = AsyncMock(
                return_value=mock_resp
            )

            result = asyncio.run(get_article("missing"))

        assert result == {"title": "", "content": "", "tags": []}

    def test_get_article_connection_error_returns_empty_article(self):
        with patch("athena_client.httpx.AsyncClient") as mock_http:
            mock_http.return_value.__aenter__.return_value.get = AsyncMock(
                side_effect=httpx.ConnectError("Connection refused")
            )

            result = asyncio.run(get_article("ai-team"))

        assert result == {"title": "", "content": "", "tags": []}


class TestListKnowledge:
    def test_list_validates_articles_and_counts_only_dicts(self):
        article = {"id": "a1", "title": "T1", "tags": ["ops"]}
        with patch("athena_client.httpx.AsyncClient") as mock_http:
            mock_resp = MagicMock(status_code=200)
            mock_resp.json.return_value = {"articles": [article, None], "count": 2}
            get = AsyncMock(return_value=mock_resp)
            mock_http.return_value.__aenter__.return_value.get = get

            result = asyncio.run(list_knowledge())

        assert isinstance(result, KnowledgeListResponse)
        assert result.articles == [KnowledgeArticle(**article)]
        assert result.count == 1
        assert result.degraded is False
        get.assert_awaited_once_with(
            f"{settings.athena_svc_url.rstrip('/')}/wiki", headers=correlation_headers()
        )

    def test_list_non_200_degrades(self, caplog):
        with patch("athena_client.httpx.AsyncClient") as mock_http:
            mock_http.return_value.__aenter__.return_value.get = AsyncMock(
                return_value=MagicMock(status_code=500, text="server error")
            )

            result = asyncio.run(list_knowledge())

        assert result == KnowledgeListResponse(articles=[], count=0, degraded=True)
        assert (
            "athena_client",
            logging.ERROR,
            "athena list knowledge returned 500: server error",
        ) in caplog.record_tuples

    def test_list_connection_failure_degrades(self, caplog):
        with patch("athena_client.httpx.AsyncClient") as mock_http:
            mock_http.return_value.__aenter__.return_value.get = AsyncMock(
                side_effect=httpx.ConnectError("refused")
            )

            result = asyncio.run(list_knowledge())

        assert result == KnowledgeListResponse(articles=[], count=0, degraded=True)
        assert (
            "athena_client",
            logging.ERROR,
            "athena list knowledge failed: refused",
        ) in caplog.record_tuples


class TestPublishKnowledge:
    def test_publish_sends_request_and_returns_saved_article(self):
        request = PublishKnowledgeRequest(id="a1", title="T1", content="C1")
        payload = {**request.model_dump(), "created_at": "2026-12-19"}
        with patch("athena_client.httpx.AsyncClient") as mock_http:
            mock_resp = MagicMock(status_code=201)
            mock_resp.json.return_value = payload
            post = AsyncMock(return_value=mock_resp)
            mock_http.return_value.__aenter__.return_value.post = post

            result = asyncio.run(publish_knowledge(request))

        assert result == PublishKnowledgeResponse(
            article=KnowledgeArticle(**payload), published=True, degraded=False
        )
        post.assert_awaited_once_with(
            f"{settings.athena_svc_url.rstrip('/')}/wiki",
            headers=correlation_headers(),
            json=request.model_dump(),
        )

    def test_publish_non_success_status_degrades(self, caplog):
        with patch("athena_client.httpx.AsyncClient") as mock_http:
            mock_http.return_value.__aenter__.return_value.post = AsyncMock(
                return_value=MagicMock(status_code=500, text="server error")
            )

            result = asyncio.run(publish_knowledge(id="a1", title="T1"))

        assert result == PublishKnowledgeResponse(
            article=None, published=False, degraded=True
        )
        assert (
            "athena_client",
            logging.ERROR,
            "athena publish knowledge returned 500: server error",
        ) in caplog.record_tuples

    def test_publish_connection_failure_degrades(self, caplog):
        with patch("athena_client.httpx.AsyncClient") as mock_http:
            mock_http.return_value.__aenter__.return_value.post = AsyncMock(
                side_effect=httpx.ConnectError("down")
            )

            result = asyncio.run(publish_knowledge(id="a1", title="T1"))

        assert result == PublishKnowledgeResponse(
            article=None, published=False, degraded=True
        )
        assert (
            "athena_client",
            logging.ERROR,
            "athena publish knowledge failed: down",
        ) in caplog.record_tuples

    @pytest.mark.parametrize("as_dict", [True, False])
    def test_publish_normalizes_dict_and_keyword_fields(self, as_dict):
        fields = {"id": "x", "title": "T", "content": "C"}
        with patch("athena_client.httpx.AsyncClient") as mock_http:
            mock_resp = MagicMock(status_code=200)
            mock_resp.json.return_value = fields
            post = AsyncMock(return_value=mock_resp)
            mock_http.return_value.__aenter__.return_value.post = post

            result = asyncio.run(
                publish_knowledge(fields) if as_dict else publish_knowledge(**fields)
            )

        assert result.published is True
        assert post.await_args.kwargs["json"] == PublishKnowledgeRequest(
            **fields
        ).model_dump()

    @pytest.mark.parametrize("fields", [{"id": "", "title": "T"}, {"id": "x", "title": ""}])
    def test_publish_rejects_empty_id_or_title_before_http(self, fields):
        with patch("athena_client.httpx.AsyncClient") as mock_http:
            with pytest.raises(ValidationError):
                asyncio.run(publish_knowledge(**fields))

        mock_http.assert_not_called()


def test_knowledge_model_aliases_and_snake_case_dump():
    assert KnowledgeArticleRequest is PublishKnowledgeRequest
    assert KnowledgeArticleResponse is KnowledgeArticle
    assert KnowledgeList is KnowledgeListResponse
    assert KnowledgeArticle(id="a1", title="T1").model_dump() == {
        "id": "a1",
        "title": "T1",
        "content": "",
        "tags": [],
        "files": [],
        "author": "unknown",
        "created_at": "",
        "updated_at": "",
    }
