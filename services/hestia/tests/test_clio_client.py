"""Tests for the Clio wiki write client."""

import asyncio
import logging
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from athena_client import UpstreamError
from clio_client import (
    ClioConflictError,
    get_item,
    get_item_strict,
    put_wiki_article,
    query_items,
    update_item_fields,
    update_wiki_article,
)


@pytest.fixture
def clio_http(monkeypatch):
    with patch("clio_client.httpx.AsyncClient") as factory:
        monkeypatch.setattr("clio_client.settings.clio_svc_url", "http://clio/")
        yield factory.return_value.__aenter__.return_value


@pytest.mark.parametrize("status", [404, 503])
def test_strict_read_only_treats_404_as_absent(clio_http, status):
    clio_http.get.return_value = httpx.Response(status)
    if status == 404:
        assert asyncio.run(get_item_strict("po", "specs:COM-1")) is None
    else:
        with pytest.raises(UpstreamError, match="clio get item failed: HTTP 503"):
            asyncio.run(get_item_strict("po", "specs:COM-1"))
        assert asyncio.run(get_item("po", "specs:COM-1")) is None


def test_strict_read_returns_item_and_rejects_missing_200_item(clio_http):
    clio_http.get.return_value = httpx.Response(
        200, json={"item": {"test_notes": "Notes"}}
    )
    assert asyncio.run(get_item_strict("po", "specs:COM-1")) == {"test_notes": "Notes"}
    assert clio_http.get.await_args.args == ("http://clio/vimal/item/po",)
    assert clio_http.get.await_args.kwargs["params"] == {"id": "specs:COM-1"}
    clio_http.get.return_value = httpx.Response(200, json={})
    with pytest.raises(UpstreamError, match="missing or invalid item"):
        asyncio.run(get_item_strict("po", "specs:COM-1"))


def test_field_update_builds_atomic_request(clio_http):
    item = {"app": "po", "id": "specs:COM-1", "qa_verdict": "pass", "qa_reviewer": "qa"}
    clio_http.put.return_value = httpx.Response(200, json={"item": item})
    result = asyncio.run(
        update_item_fields(
            "po",
            "specs:COM-1",
            {"qa_verdict": "pass", "qa_reviewer": "qa"},
            remove_fields=["qa_submission_token"],
            condition_expression="#token = :expected_token",
            condition_attr_names={"#token": "qa_submission_token"},
            condition_attr_values={":expected_token": "submission"},
        )
    )
    assert result == item
    assert clio_http.put.await_args.args == ("http://clio/vimal/item",)
    assert clio_http.put.await_args.kwargs["json"] == {
        "key": {"app": "po", "id": "specs:COM-1"},
        "update_expression": "SET #f0 = :v0, #f1 = :v1 REMOVE #r0",
        "expression_attr_names": {
            "#f0": "qa_verdict",
            "#f1": "qa_reviewer",
            "#r0": "qa_submission_token",
            "#token": "qa_submission_token",
        },
        "expression_attr_values": {
            ":v0": "pass",
            ":v1": "qa",
            ":expected_token": "submission",
        },
        "condition_expression": "#token = :expected_token",
    }


def test_field_update_can_remove_without_setting_fields(clio_http):
    clio_http.put.return_value = httpx.Response(
        200, json={"item": {"id": "specs:COM-1"}}
    )
    asyncio.run(
        update_item_fields("po", "specs:COM-1", {}, remove_fields=["completed_at"])
    )
    payload = clio_http.put.await_args.kwargs["json"]
    assert payload["update_expression"] == "REMOVE #r0"
    assert payload["expression_attr_values"] == {}
    assert "condition_expression" not in payload


@pytest.mark.parametrize(
    "status, error", [(409, ClioConflictError), (503, UpstreamError)]
)
def test_field_update_distinguishes_conflict(clio_http, status, error):
    clio_http.put.return_value = httpx.Response(status)
    with pytest.raises(error, match=str(status)) as raised:
        asyncio.run(update_item_fields("po", "specs:COM-1", {"qa_verdict": "pass"}))
    assert type(raised.value) is error


def test_strict_read_and_field_update_wrap_transport_errors(clio_http):
    clio_http.get.side_effect = clio_http.put.side_effect = httpx.ConnectError(
        "offline"
    )
    with pytest.raises(UpstreamError, match="clio get item failed: offline"):
        asyncio.run(get_item_strict("po", "specs:COM-1"))
    with pytest.raises(UpstreamError, match="clio update item failed: offline"):
        asyncio.run(update_item_fields("po", "specs:COM-1", {"qa_verdict": "pass"}))


def test_query_items_default_timeout_is_10s_for_small_app(monkeypatch):
    items = [{"app": "po", "id": "specs:COM-1"}]
    monkeypatch.setattr("clio_client.settings.clio_svc_url", "http://clio/")
    with patch("clio_client.httpx.AsyncClient") as factory:
        post = AsyncMock(return_value=httpx.Response(200, json={"items": items}))
        factory.return_value.__aenter__.return_value.post = post
        result = asyncio.run(query_items("po", id_prefix="specs:"))

    factory.assert_called_once_with(timeout=10.0)
    assert result == items
    assert post.await_args.kwargs["json"] == {
        "key_condition_expression": "app = :app AND begins_with(id, :prefix)",
        "expression_attr_values": {":app": "po", ":prefix": "specs:"},
    }


def test_query_items_honors_longer_timeout_for_code_analysis(monkeypatch):
    items = [
        {
            "app": "code-analysis",
            "id": "COM-6682",
            "analysis": {
                "effort": "M",
                "affected_files": [f"f{i}.py" for i in range(10)],
            },
        }
    ]
    monkeypatch.setattr("clio_client.settings.clio_svc_url", "http://clio/")
    with patch("clio_client.httpx.AsyncClient") as factory:
        factory.return_value.__aenter__.return_value.post = AsyncMock(
            return_value=httpx.Response(200, json={"items": items})
        )
        result = asyncio.run(query_items("code-analysis", timeout=60.0))

    factory.assert_called_once_with(timeout=60.0)
    assert factory.call_args.kwargs["timeout"] > 18.7 > 10.0
    assert result == items


def test_query_items_read_timeout_still_fails_soft_by_default(clio_http, caplog):
    clio_http.post.side_effect = httpx.ReadTimeout("timed out")
    with caplog.at_level(logging.WARNING, logger="clio_client"):
        result = asyncio.run(query_items("code-analysis", timeout=60.0))

    assert result == []
    assert "clio query items failed" in caplog.text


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
        assert captured["json"]["author"] == "elara"

    def test_author_can_be_overridden_for_owned_articles(self):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {}
        captured = {}
        with patch("clio_client.httpx.AsyncClient") as mock_client:
            post_mock = AsyncMock(return_value=mock_resp)
            mock_client.return_value.__aenter__.return_value.post = post_mock

            async def _capture():
                await put_wiki_article(
                    "qa-standards", "QA", "body", ["qa"], author="quality-analyst"
                )
                captured["json"] = post_mock.call_args.kwargs["json"]

            asyncio.run(_capture())

        assert captured["json"]["author"] == "quality-analyst"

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
