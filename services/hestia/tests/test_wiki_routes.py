"""Tests for wiki routes."""

from unittest.mock import AsyncMock, patch

from athena_client import UpstreamError


def test_wiki_route_registered():
    from src.main import app

    assert "/wiki/{article_id}" in {r.path for r in app.routes}


def test_get_wiki_article_returns_content(client, admin_headers):
    article = {
        "id": "ci-cd-practices",
        "title": "CI/CD Best Practices",
        "content": "hello",
        "tags": ["ci"],
    }
    with patch("sophia_routes.get_article", new=AsyncMock(return_value=article)):
        resp = client.get("/wiki/ci-cd-practices", headers=admin_headers)

    assert resp.status_code == 200
    body = resp.json()
    assert body["id"] == "ci-cd-practices"
    assert body["title"] == "CI/CD Best Practices"
    assert body["content"] == "hello"
    assert body["tags"] == ["ci"]


def test_get_wiki_article_handles_missing_tags(client, admin_headers):
    article = {"id": "x", "title": "t", "content": "c"}
    with patch("sophia_routes.get_article", new=AsyncMock(return_value=article)):
        resp = client.get("/wiki/x", headers=admin_headers)

    assert resp.json()["tags"] == []


def test_get_wiki_article_non_admin_403(client, non_admin_headers):
    with patch("sophia_routes.get_article", new=AsyncMock()):
        resp = client.get("/wiki/x", headers=non_admin_headers)

    assert resp.status_code == 403


def test_get_wiki_article_upstream_error(client, admin_headers):
    with patch(
        "sophia_routes.get_article",
        new=AsyncMock(side_effect=UpstreamError("boom")),
    ):
        resp = client.get("/wiki/x", headers=admin_headers)

    assert resp.status_code == 502
