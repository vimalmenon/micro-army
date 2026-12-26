"""Tests for wiki routes."""

from unittest.mock import AsyncMock, patch

from athena_client import UpstreamError


def test_wiki_route_registered():
    from src.main import app

    paths = {r.path for r in app.routes}
    assert "/wiki/{article_id}" in paths
    assert "/wiki" in paths
    assert "/wiki/search/{query}" in paths


def test_list_wiki_articles_returns_summaries(client, admin_headers):
    articles = [
        {
            "id": "a1",
            "title": "Article 1",
            "tags": ["one"],
            "author": "elara",
            "updated_at": "2026-01-01",
        }
    ]
    with patch("sophia_routes.list_articles", new=AsyncMock(return_value=articles)):
        resp = client.get("/wiki", headers=admin_headers)

    assert resp.status_code == 200
    assert resp.json() == {"articles": articles, "count": 1}


def test_list_wiki_articles_non_admin_403(client, non_admin_headers):
    with patch("sophia_routes.list_articles", new=AsyncMock()):
        resp = client.get("/wiki", headers=non_admin_headers)

    assert resp.status_code == 403


def test_list_wiki_articles_upstream_error(client, admin_headers):
    with patch(
        "sophia_routes.list_articles",
        new=AsyncMock(side_effect=UpstreamError("boom")),
    ):
        resp = client.get("/wiki", headers=admin_headers)

    assert resp.status_code == 502


def test_search_wiki_articles_returns_summaries(client, admin_headers):
    articles = [{"id": "a1", "title": "Article 1"}]
    with patch("sophia_routes.search_articles", new=AsyncMock(return_value=articles)):
        resp = client.get("/wiki/search/article", headers=admin_headers)

    assert resp.status_code == 200
    assert resp.json() == {
        "articles": [
            {
                "id": "a1",
                "title": "Article 1",
                "tags": [],
                "author": "unknown",
                "updated_at": "",
            }
        ],
        "count": 1,
    }


def test_search_wiki_articles_non_admin_403(client, non_admin_headers):
    with patch("sophia_routes.search_articles", new=AsyncMock()):
        resp = client.get("/wiki/search/article", headers=non_admin_headers)

    assert resp.status_code == 403


def test_search_wiki_articles_upstream_error(client, admin_headers):
    with patch(
        "sophia_routes.search_articles",
        new=AsyncMock(side_effect=UpstreamError("boom")),
    ):
        resp = client.get("/wiki/search/article", headers=admin_headers)

    assert resp.status_code == 502


def test_update_wiki_article_returns_content(client, admin_headers):
    article = {"id": "a1", "title": "Updated", "content": "new", "tags": ["tag"]}
    with patch(
        "sophia_routes.update_wiki_article", new=AsyncMock(return_value=article)
    ):
        resp = client.put("/wiki/a1", headers=admin_headers, json={"title": "Updated"})

    assert resp.status_code == 200
    assert resp.json() == article


def test_update_wiki_article_non_admin_403(client, non_admin_headers):
    with patch("sophia_routes.update_wiki_article", new=AsyncMock()):
        resp = client.put(
            "/wiki/a1", headers=non_admin_headers, json={"title": "Updated"}
        )

    assert resp.status_code == 403


def test_update_wiki_article_upstream_error(client, admin_headers):
    with patch(
        "sophia_routes.update_wiki_article",
        new=AsyncMock(side_effect=UpstreamError("boom")),
    ):
        resp = client.put("/wiki/a1", headers=admin_headers, json={"title": "Updated"})

    assert resp.status_code == 502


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


def test_get_wiki_article_upstream_error_returns_empty(client, admin_headers):
    with patch(
        "sophia_routes.get_article",
        new=AsyncMock(return_value={"title": "", "content": "", "tags": []}),
    ):
        resp = client.get("/wiki/x", headers=admin_headers)

    assert resp.status_code == 200
    assert resp.json()["title"] == ""
    assert resp.json()["content"] == ""
