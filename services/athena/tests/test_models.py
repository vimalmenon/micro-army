"""Tests for Pydantic models used in athena."""
import asyncio
import json
from unittest.mock import AsyncMock, patch

import pydantic
import pytest

import main as athena_main
from models import CreateArticleRequest, HealthResponse, UpdateArticleRequest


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
