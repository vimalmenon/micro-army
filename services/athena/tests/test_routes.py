"""Tests for athena FastAPI routes."""

import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException, status

import main


class TestHealth:
    def test_returns_ok(self, client, mock_dynamo_transport):
        resp = client.get("/health")
        assert resp.status_code == status.HTTP_200_OK
        assert resp.json() == {"status": "ok", "service": "athena"}


class TestCreateArticle:
    def test_creates_successfully(self, client, mock_dynamo_transport):
        body = {
            "id": "restart-n8n",
            "title": "How to restart n8n",
            "content": "Run `kubectl rollout restart -n n8n deploy/n8n`",
            "tags": ["homelab", "k8s"],
        }
        resp = client.post("/wiki", json=body)
        assert resp.status_code == status.HTTP_201_CREATED
        data = resp.json()
        assert data["id"] == "restart-n8n"
        assert data["title"] == "How to restart n8n"
        assert "homelab" in data["tags"]
        assert data["app"] == "wiki"
        assert data["author"] == "elara"
        assert data["created_at"] != ""
        assert data["created_at"] == data["updated_at"]

    def test_dynamo_svc_error(self, client, mock_dynamo_transport):
        mock_dynamo_transport.response_status = 500

        resp = client.post(
            "/wiki",
            json={"id": "fails", "title": "Fail", "content": "Body", "tags": []},
        )
        assert resp.status_code == 502
        assert "Upstream error" in resp.json()["detail"]

    def test_invalid_slug(self, client, mock_dynamo_transport):
        resp = client.post(
            "/wiki",
            json={"id": "BAD SLUG", "title": "Test", "content": "Body", "tags": []},
        )
        assert resp.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY

    def test_missing_id(self, client, mock_dynamo_transport):
        resp = client.post("/wiki", json={"title": "Missing ID"})
        assert resp.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY


class TestListArticles:
    def test_lists_articles(self, client, mock_dynamo_transport):
        # Response shape from POST /vimal/scan
        mock_dynamo_transport.response_data = {
            "items": [
                {
                    "app": "wiki",
                    "id": "a1",
                    "title": "Article 1",
                    "content": "Body",
                    "tags": ["homelab"],
                    "files": [],
                    "author": "elara",
                    "created_at": "",
                    "updated_at": "",
                },
                {
                    "app": "wiki",
                    "id": "a2",
                    "title": "Article 2",
                    "content": "Body",
                    "tags": ["youtube"],
                    "files": [],
                    "author": "elara",
                    "created_at": "",
                    "updated_at": "",
                },
            ],
            "count": 2,
        }

        resp = client.get("/wiki")
        assert resp.status_code == 200
        data = resp.json()
        assert data["count"] == 2
        assert len(data["articles"]) == 2

    def test_filter_by_tag(self, client, mock_dynamo_transport):
        mock_dynamo_transport.response_data = {
            "items": [
                {
                    "app": "wiki",
                    "id": "a1",
                    "title": "A1",
                    "content": "",
                    "tags": ["homelab"],
                    "files": [],
                    "author": "elara",
                    "created_at": "",
                    "updated_at": "",
                },
                {
                    "app": "wiki",
                    "id": "a2",
                    "title": "A2",
                    "content": "",
                    "tags": ["youtube"],
                    "files": [],
                    "author": "elara",
                    "created_at": "",
                    "updated_at": "",
                },
            ],
            "count": 2,
        }

        resp = client.get("/wiki?tag=homelab")
        assert resp.status_code == 200
        data = resp.json()
        assert data["count"] == 1
        assert data["articles"][0]["id"] == "a1"


class TestGetArticle:
    def test_gets_article(self, client, mock_dynamo_transport):
        # Response shape from GET /vimal/item/{app}?id=...
        mock_dynamo_transport.response_data = {
            "item": {
                "app": "wiki",
                "id": "my-article",
                "title": "My Title",
                "content": "Body",
                "tags": ["test"],
                "files": [],
                "author": "elara",
                "created_at": "2026-01-01T00:00:00Z",
                "updated_at": "2026-01-01T00:00:00Z",
            }
        }

        resp = client.get("/wiki/my-article")
        assert resp.status_code == 200
        assert resp.json()["id"] == "my-article"

    def test_not_found(self, client, mock_dynamo_transport):
        mock_dynamo_transport.response_status = 404

        resp = client.get("/wiki/unknown")
        assert resp.status_code == 404


class TestUpdateArticle:
    def test_updates_successfully(self, client, mock_dynamo_transport):
        mock_dynamo_transport.response_data = {
            "item": {
                "app": "wiki",
                "id": "test-article",
                "title": "Old title",
                "content": "Old body",
                "tags": ["old"],
                "files": [],
                "author": "elara",
                "created_at": "2026-01-01T00:00:00Z",
                "updated_at": "2026-01-01T00:00:00Z",
            }
        }

        resp = client.put(
            "/wiki/test-article", json={"title": "New title", "tags": ["new"]}
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["title"] == "New title"
        assert data["tags"] == ["new"]

    def test_not_found(self, client, mock_dynamo_transport):
        mock_dynamo_transport.response_status = 404

        resp = client.put("/wiki/unknown", json={"title": "Nope"})
        assert resp.status_code == 404


class TestDeleteArticle:
    def test_deletes_successfully(self, client, mock_dynamo_transport):
        mock_dynamo_transport.response_data = {
            "item": {
                "app": "wiki",
                "id": "del-article",
                "title": "Delete me",
                "content": "Bye",
                "tags": [],
                "files": [],
                "author": "elara",
                "created_at": "2026-01-01T00:00:00Z",
                "updated_at": "2026-01-01T00:00:00Z",
            }
        }

        resp = client.delete("/wiki/del-article")
        assert resp.status_code == 200
        assert resp.json()["deleted"] is True

    def test_not_found(self, client, mock_dynamo_transport):
        mock_dynamo_transport.response_status = 404

        resp = client.delete("/wiki/unknown")
        assert resp.status_code == 404


class TestSearch:
    def test_search_finds_match(self, client, mock_dynamo_transport):
        mock_dynamo_transport.response_data = {
            "items": [
                {
                    "app": "wiki",
                    "id": "n8n-restart",
                    "title": "Restart n8n",
                    "content": "kubectl rollout",
                    "tags": ["k8s"],
                    "files": [],
                    "author": "elara",
                    "created_at": "",
                    "updated_at": "",
                },
                {
                    "app": "wiki",
                    "id": "grafana-setup",
                    "title": "Grafana setup",
                    "content": "Dashboard config",
                    "tags": ["monitoring"],
                    "files": [],
                    "author": "elara",
                    "created_at": "",
                    "updated_at": "",
                },
            ],
            "count": 2,
        }

        resp = client.get("/wiki/search/n8n")
        assert resp.status_code == 200
        data = resp.json()
        assert data["count"] == 1
        assert data["articles"][0]["id"] == "n8n-restart"

    def test_search_no_matches(self, client, mock_dynamo_transport):
        mock_dynamo_transport.response_data = {
            "items": [
                {
                    "app": "wiki",
                    "id": "test",
                    "title": "Test",
                    "content": "Body",
                    "tags": [],
                    "files": [],
                    "author": "elara",
                    "created_at": "",
                    "updated_at": "",
                },
            ],
            "count": 1,
        }

        resp = client.get("/wiki/search/zzzzzz")
        assert resp.status_code == 200
        assert resp.json()["count"] == 0


class TestKnowledgeBrowseHandlers:
    @staticmethod
    def _entry():
        return {
            "app": "wiki",
            "id": "K-1",
            "title": "Runbook",
            "body": "## Steps",
            "content": "## Steps",
            "tags": ["ops"],
            "metadata": {"s3_key": "knowledge/K-1.md"},
            "author": "oracle",
            "created_at": "2026-01-01T00:00:00+00:00",
            "updated_at": "2026-01-02T00:00:00+00:00",
        }

    def test_list_handler_returns_items_and_logs_info(self, caplog):
        fetch_all = AsyncMock(return_value=[self._entry()])

        with (
            patch.object(main, "_fetch_all_items", new=fetch_all),
            caplog.at_level(logging.INFO, logger=main.__name__),
        ):
            result = asyncio.run(main.browse_knowledge())

        fetch_all.assert_awaited_once_with(main.APP_PARTITION)
        assert len(result["items"]) == 1
        item = result["items"][0]
        assert item["id"] == "K-1"
        assert item["title"] == "Runbook"
        assert item["body"] == "## Steps"
        assert item["tags"] == ["ops"]
        assert "content" not in item
        assert any(
            r.levelno == logging.INFO and "count=1" in r.getMessage()
            for r in caplog.records
        )

    def test_get_handler_returns_single_entry_with_s3_body_and_logs_info(self, caplog):
        fetch_item = AsyncMock(return_value=self._entry())
        fetch_body = AsyncMock(return_value="## Body from S3")

        with (
            patch.object(main, "_fetch_item", new=fetch_item),
            patch.object(main, "fetch_knowledge_body", new=fetch_body),
            caplog.at_level(logging.INFO, logger=main.__name__),
        ):
            result = asyncio.run(main.get_knowledge_entry("K-1"))

        fetch_item.assert_awaited_once_with(main.APP_PARTITION, "K-1")
        fetch_body.assert_awaited_once_with(self._entry())
        assert result["id"] == "K-1"
        assert result["body"] == "## Body from S3"
        assert result["tags"] == ["ops"]
        assert any(
            r.levelno == logging.INFO and "K-1" in r.getMessage()
            for r in caplog.records
        )

    def test_get_handler_missing_entry_raises_404(self):
        with patch.object(main, "_fetch_item", new=AsyncMock(return_value=None)):
            with pytest.raises(HTTPException) as exc_info:
                asyncio.run(main.get_knowledge_entry("missing"))

        assert exc_info.value.status_code == 404

    def test_browse_handler_upstream_error_raises(self):
        failing = AsyncMock(
            side_effect=HTTPException(status_code=502, detail="Upstream error")
        )
        with patch.object(main, "_fetch_all_items", new=failing):
            with pytest.raises(HTTPException) as exc_info:
                asyncio.run(main.browse_knowledge())

        assert exc_info.value.status_code == 502

    def test_fetch_knowledge_body_reads_s3(self):
        fetch_s3 = AsyncMock(return_value=SimpleNamespace(content=b"## Body from S3"))

        with patch.object(main, "_call_s3", new=fetch_s3):
            body = asyncio.run(main.fetch_knowledge_body(self._entry()))

        assert body == "## Body from S3"
        fetch_s3.assert_awaited_once_with(
            "GET",
            "/bytes",
            name="K-1",
            key="knowledge/K-1.md",
        )

    def test_get_handler_degrades_when_s3_fetch_fails(self, caplog):
        entry = self._entry()
        fetch_s3 = AsyncMock(side_effect=RuntimeError("s3 down"))

        with (
            patch.object(main, "_fetch_item", new=AsyncMock(return_value=entry)),
            patch.object(main, "_call_s3", new=fetch_s3),
            caplog.at_level(logging.ERROR, logger=main.__name__),
        ):
            result = asyncio.run(main.get_knowledge_entry("K-1"))

        assert result["id"] == "K-1"
        assert result["body"] == "## Steps"
        assert any(
            r.levelno == logging.ERROR and "s3 down" in r.getMessage()
            for r in caplog.records
        )

    def test_browse_route_returns_items_wrapper(self, client, mock_dynamo_transport):
        mock_dynamo_transport.response_data = {"items": [self._entry()]}

        resp = client.get("/wiki/knowledge")

        assert resp.status_code == 200
        data = resp.json()
        assert len(data["items"]) == 1
        assert data["items"][0]["id"] == "K-1"
