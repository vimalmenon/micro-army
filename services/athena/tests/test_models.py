"""Tests for Pydantic models used in athena."""

import asyncio
import json
from datetime import datetime
from unittest.mock import AsyncMock, patch

import main as athena_main
import pydantic
import pytest
from models import (
    ArticleResponse,
    CreateArticleRequest,
    HealthResponse,
    KnowledgeEntry,
    KnowledgeListResponse,
    PublishRequest,
    PublishResponse,
    UpdateArticleRequest,
)


class TestHealthResponse:
    def test_defaults(self):
        resp = HealthResponse()
        assert resp.status == "ok"
        assert resp.service == "athena"

    def test_serialization(self):
        data = json.loads(HealthResponse().model_dump_json())
        assert data == {"status": "ok", "service": "athena"}


class TestCreateArticleRequest:
    def test_valid(self):
        req = CreateArticleRequest(
            id="restart-n8n",
            title="Restart n8n",
            content="Steps to restart",
            tags=["homelab", "k8s"],
        )
        assert req.id == "restart-n8n"
        assert req.title == "Restart n8n"
        assert req.tags == ["homelab", "k8s"]

    def test_slug_validation_valid(self):
        valid_slugs = ["hello-world", "test123", "a", "n8n-restart-deploy"]
        for slug in valid_slugs:
            req = CreateArticleRequest(id=slug, title="Test")
            assert req.id == slug

    def test_slug_validation_invalid(self):
        invalid_slugs = [
            "-leading-hyphen",
            "trailing-hyphen-",
            "CAPS",
            "has spaces",
            "special!chars",
            "a" * 200,  # exceeds 128
        ]
        for slug in invalid_slugs:
            with pytest.raises(pydantic.ValidationError):
                CreateArticleRequest(id=slug, title="Test")

    def test_tags_normalised(self):
        req = CreateArticleRequest(
            id="test", title="Test", tags=["  Homelab ", "K8S ", "  N8n  "]
        )
        assert req.tags == ["homelab", "k8s", "n8n"]

    def test_missing_title(self):
        with pytest.raises(pydantic.ValidationError):
            CreateArticleRequest(id="test")

    def test_empty_id(self):
        with pytest.raises(pydantic.ValidationError):
            CreateArticleRequest(id="", title="Test")


class TestUpdateArticleRequest:
    def test_partial_update_title_only(self):
        req = UpdateArticleRequest(title="New title")
        assert req.title == "New title"
        assert req.content is None
        assert req.tags is None

    def test_partial_update_all_fields(self):
        req = UpdateArticleRequest(
            title="New", content="Updated body", tags=["homelab"]
        )
        assert req.title == "New"
        assert req.content == "Updated body"
        assert req.tags == ["homelab"]


def test_athena_dry_run_put_item_not_awaited(capsys, monkeypatch):
    items = [{"app": "wiki", "id": "a"}, {"app": "wiki", "id": "b"}]
    put_item_mock = AsyncMock(return_value={"item": {"ok": True}})
    monkeypatch.setattr(athena_main, "put_item", put_item_mock)

    with patch.object(athena_main, "_fetch_all_items", AsyncMock(return_value=items)):
        code = athena_main.main([])

    assert code == 0
    out = capsys.readouterr().out
    assert "Total stories: 2" in out
    assert "Writes: 0" in out
    assert "DRY RUN" in out
    put_item_mock.assert_not_awaited()


def test_athena_apply_flag_put_item_awaited(capsys, monkeypatch):
    items = [{"app": "wiki", "id": "a"}]
    put_item_mock = AsyncMock(return_value={"item": {"ok": True}})
    monkeypatch.setattr(athena_main, "put_item", put_item_mock)

    with patch.object(athena_main, "_fetch_all_items", AsyncMock(return_value=items)):
        code = athena_main.main(["--apply"])

    assert code == 0
    out = capsys.readouterr().out
    assert "Writes: 1" in out
    assert "DRY RUN" not in out
    put_item_mock.assert_awaited_once_with({"app": "wiki", "id": "a"}, apply=True)


def test_run_backfill_apply_flag_controls_put_item_awaits(monkeypatch):
    put_item_mock = AsyncMock(return_value={"ok": True})
    monkeypatch.setattr(athena_main, "put_item", put_item_mock)

    dry = asyncio.run(athena_main.run_backfill([{"id": "a"}], apply=False))
    assert dry["written"] == 0
    assert put_item_mock.await_count == 0

    wet = asyncio.run(athena_main.run_backfill([{"id": "a"}], apply=True))
    assert wet["written"] == 1
    put_item_mock.assert_awaited_once_with({"id": "a"}, apply=True)


class TestPublishRequest:
    def test_valid(self) -> None:
        req = PublishRequest(body="# Entry", tags=["wiki"], metadata={"draft": False})
        assert req.body == "# Entry"
        assert req.tags == ["wiki"]
        assert req.metadata == {"draft": False}

    def test_tags_normalised(self) -> None:
        req = PublishRequest(body="Entry", tags=["  Home Lab ", "K8S "])
        assert req.tags == ["home-lab", "k8s"]

    def test_defaults(self) -> None:
        req = PublishRequest(body="Entry")
        assert req.tags == []
        assert req.metadata == {}

    def test_empty_body(self) -> None:
        with pytest.raises(pydantic.ValidationError):
            PublishRequest(body="")

    def test_missing_body(self) -> None:
        with pytest.raises(pydantic.ValidationError):
            PublishRequest()


class TestPublishResponse:
    def test_missing_id(self) -> None:
        with pytest.raises(pydantic.ValidationError):
            PublishResponse()

    def test_defaults(self) -> None:
        resp = PublishResponse(id="entry")
        assert resp.created_at == ""
        assert resp.updated_at == ""

    def test_serialization(self) -> None:
        data = json.loads(PublishResponse(id="entry").model_dump_json())
        assert data == {"id": "entry", "created_at": "", "updated_at": ""}


class TestKnowledgeEntry:
    def test_accepts_snake_case_fields_and_iso_timestamps(self) -> None:
        entry = KnowledgeEntry(
            id="restart-n8n",
            title="Restart n8n",
            body="# Restart n8n",
            tags=["homelab", "k8s"],
            metadata={"source": "athena"},
            author="athena",
            created_at="2026-12-18T10:00:00+00:00",
            updated_at="2026-12-18T11:30:00Z",
        )

        data = json.loads(entry.model_dump_json())
        assert set(data) == {
            "app",
            "id",
            "title",
            "body",
            "tags",
            "metadata",
            "author",
            "created_at",
            "updated_at",
        }
        assert all(key == key.lower() for key in data)
        assert data["created_at"] == "2026-12-18T10:00:00+00:00"
        assert data["updated_at"] == "2026-12-18T11:30:00Z"
        assert datetime.fromisoformat(data["created_at"])
        assert entry.app == "wiki"

    def test_rejects_non_iso_timestamps(self) -> None:
        for field in ("created_at", "updated_at"):
            with pytest.raises(pydantic.ValidationError, match=field):
                KnowledgeEntry(id="entry", **{field: "not-a-timestamp"})

    def test_defaults(self) -> None:
        entry = KnowledgeEntry(id="entry")
        assert entry.title == ""
        assert entry.body == ""
        assert entry.tags == []
        assert entry.metadata == {}
        assert entry.created_at == ""
        assert entry.updated_at == ""

    def test_requires_id(self) -> None:
        with pytest.raises(pydantic.ValidationError):
            KnowledgeEntry()


class TestKnowledgeListResponse:
    def test_serialized_shape_is_items_list(self) -> None:
        entry = KnowledgeEntry(
            id="entry-1",
            title="Entry 1",
            created_at="2026-12-18T10:00:00+00:00",
            updated_at="2026-12-18T10:00:00+00:00",
        )
        response = KnowledgeListResponse(items=[entry])

        assert json.loads(response.model_dump_json()) == {"items": [entry.model_dump()]}
        assert list(response.model_dump()) == ["items"]

    def test_empty_list_serializes_as_empty_items(self) -> None:
        assert KnowledgeListResponse().model_dump() == {"items": []}


def test_article_response_from_migrated_wiki_item():
    """COM-50: migrated DynamoDB wiki items map losslessly via ArticleResponse.from_dynamo."""
    item = {
        "app": "wiki",
        "id": "ai-team",
        "title": "AI Team",
        "content": "# AI Team\n\nOracle, Sophia, Product Owner.",
        "tags": ["ai", "agents", "team"],
        "files": [{"name": "org.png", "size": 42}],
        "author": "elara",
        "created_at": "2026-12-07T23:58:56Z",
        "updated_at": "2026-12-08T01:02:03+00:00",
    }
    article = ArticleResponse.from_dynamo(item)
    assert article.model_dump() == item


def test_article_response_from_migrated_wiki_item_defaults():
    article = ArticleResponse.from_dynamo(
        {"app": "wiki", "id": "legacy", "title": "Legacy", "content": "Body"}
    )
    assert article.app == "wiki"
    assert article.id == "legacy"
    assert article.title == "Legacy"
    assert article.content == "Body"
    assert article.tags == []
    assert article.files == []
    assert article.author == "unknown"
    assert article.created_at == ""
    assert article.updated_at == ""
