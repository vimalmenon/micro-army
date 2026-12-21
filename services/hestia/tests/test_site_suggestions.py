import asyncio
import json
from datetime import datetime, timedelta
from functools import partial
from unittest.mock import AsyncMock
from uuid import UUID

import httpx
import pytest
import site_suggestions as suggestions
from athena_client import UpstreamError

HOME = "home.completeautomate.com"
VIMAL = "vimalmenon.com"
ROOT = suggestions.SITES[HOME]
ROW = {
    "page_url": ROOT,
    "title": "Improve the homepage",
    "detail": "Add a primary CTA.",
}
FIELDS = {
    "id",
    "site",
    "agent",
    "category",
    "title",
    "detail",
    "impact",
    "page_url",
    "status",
    "story_identifier",
    "created_at",
    "updated_at",
}


@pytest.fixture
def store(monkeypatch):
    items = {}

    async def put(app, id_, **fields):
        assert app == "site-suggestions"
        assert "id" not in fields and "app" not in fields
        items[id_] = {"app": app, "id": id_, **fields}
        return items[id_]

    async def query(app):
        assert app == "site-suggestions"
        return [*items.values(), "not an item"]

    monkeypatch.setattr(suggestions, "put_item", AsyncMock(side_effect=put))
    monkeypatch.setattr(suggestions, "query_items", AsyncMock(side_effect=query))
    monkeypatch.setattr(
        suggestions.issue_client,
        "create_issue",
        AsyncMock(return_value={"identifier": "COM-100"}),
    )
    return items


@pytest.fixture
def agents(monkeypatch):
    pages = [{"url": ROOT, "title": "Homepage"}]
    crawl = AsyncMock(return_value=pages)

    async def generate(prompt, *, system):
        assert json.loads(prompt) == {"site": HOME, "pages": pages}
        impact = "high" if system == suggestions.SYSTEM_PROMPTS["seo"] else "low"
        return json.dumps([{**ROW, "impact": impact}] * 2)

    monkeypatch.setattr(suggestions.site_review, "crawl_site", crawl)
    monkeypatch.setattr(suggestions, "generate_text", AsyncMock(side_effect=generate))
    return crawl


def _seed(store, *, site=HOME, agent="seo", impact="high", status="new", id_="s1"):
    store[id_] = {
        **ROW,
        "app": "site-suggestions",
        "id": id_,
        "site": site,
        "page_url": suggestions.SITES[site],
        "agent": agent,
        "category": "Messaging",
        "impact": impact,
        "status": status,
        "story_identifier": None,
        "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    }
    return store[id_]


def test_parse_agent_response_normalizes_fenced_json():
    raw = """```JSON
    {"suggestions": [
        {"title": "  Add CTA ", "description": "  Guide readers ", "impact": "URGENT", "category": " "},
        {"title": " Rework heading", "detail": "Be specific ", "impact": " HIGH ", "url": "/about", "category": " Structure "},
        {"title": ""}, {"title": 42}, "skip"
    ]}
    ```"""
    items = suggestions._parse_agent_response(
        raw, site=HOME, agent="content-strategist", pages=[]
    )
    assert items[0] == {
        "site": HOME,
        "agent": "content-strategist",
        "category": "Content Strategy",
        "title": "Add CTA",
        "detail": "Guide readers",
        "impact": "medium",
        "page_url": ROOT,
        "status": "new",
        "story_identifier": None,
    }
    assert len(items) == 2
    assert (
        items[1]["category"],
        items[1]["impact"],
        items[1]["page_url"],
        items[1]["detail"],
    ) == (
        "Structure",
        "high",
        "/about",
        "Be specific",
    )


@pytest.mark.parametrize("raw", ["not json", '{"error":"no rows"}', "null"])
def test_parse_agent_response_rejects_invalid_output(raw):
    assert (
        suggestions._parse_agent_response(raw, site=HOME, agent="seo", pages=[]) == []
    )


def test_parse_agent_response_accepts_first_list_value():
    items = suggestions._parse_agent_response(
        '{"result":[{"title":"T"}]}', site=HOME, agent="seo", pages=[]
    )
    assert items[0]["category"] == "SEO"


def test_run_saves_both_agents_and_dedupes_repeat_runs(store, agents):
    result = asyncio.run(suggestions.run_site_review(f" {HOME} "))
    agents.assert_awaited_once_with(HOME)
    assert [
        call.kwargs["system"] for call in suggestions.generate_text.await_args_list
    ] == [suggestions.SYSTEM_PROMPTS[agent] for agent in ("seo", "content-strategist")]
    assert result["site"] == HOME
    assert result["created"] == len(result["items"]) == len(store) == 2
    assert [(item["agent"], item["impact"]) for item in result["items"]] == [
        ("seo", "high"),
        ("content-strategist", "low"),
    ]
    for item in result["items"]:
        assert set(item) == FIELDS
        assert store[item["id"]] == {"app": "site-suggestions", **item}
        assert str(UUID(item["id"], version=4)) == item["id"]
        assert item["status"] == "new" and item["story_identifier"] is None
        assert item["created_at"] == item["updated_at"]
        assert datetime.fromisoformat(item["created_at"]).utcoffset() == timedelta(0)
    assert asyncio.run(suggestions.run_site_review(HOME)) == {
        "site": HOME,
        "created": 0,
        "items": [],
    }
    assert suggestions.put_item.await_count == 2


def test_agent_failure_does_not_hide_other_agent(store, agents):
    suggestions.generate_text.side_effect = [RuntimeError("offline"), json.dumps([ROW])]
    result = asyncio.run(suggestions.run_site_review(HOME))
    assert result["created"] == 1
    assert result["items"][0]["agent"] == "content-strategist"


@pytest.mark.parametrize(
    ("site", "failure", "error"),
    [
        ("example.com", None, suggestions.UnsupportedSiteError),
        (HOME, None, suggestions.SiteFetchError),
        (HOME, suggestions.SiteFetchError("offline"), suggestions.SiteFetchError),
    ],
)
def test_failed_crawl_never_loads_or_writes_suggestions(
    store, agents, site, failure, error
):
    agents.return_value = []
    agents.side_effect = failure
    with pytest.raises(error):
        asyncio.run(suggestions.run_site_review(site))
    suggestions.query_items.assert_not_awaited()
    suggestions.put_item.assert_not_awaited()
    suggestions.generate_text.assert_not_awaited()


def test_list_filters_exactly_and_hides_app(store):
    _seed(store)
    _seed(store, id_="s2", site=VIMAL, agent="content-strategist", status="dismissed")
    assert [
        item["id"] for item in asyncio.run(suggestions.list_site_suggestions(site=""))
    ] == ["s1", "s2"]
    items = asyncio.run(
        suggestions.list_site_suggestions(
            site=VIMAL, agent="content-strategist", status="dismissed"
        )
    )
    assert len(items) == 1 and items[0]["id"] == "s2" and set(items[0]) == FIELDS
    assert (
        asyncio.run(suggestions.list_site_suggestions(site=HOME, status="dismissed"))
        == []
    )
    assert asyncio.run(suggestions.list_site_suggestions(agent="unknown")) == []


def test_clio_read_failure_is_not_an_empty_store(monkeypatch):
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        partial(
            httpx.AsyncClient,
            transport=httpx.MockTransport(lambda request: httpx.Response(503)),
        ),
    )
    with pytest.raises(UpstreamError, match="clio query items returned 503"):
        asyncio.run(suggestions.list_site_suggestions())


@pytest.mark.parametrize(
    ("site", "impact", "priority", "label"),
    [
        (HOME, "high", 2, "profile:completeautomate"),
        (VIMAL, "low", 4, "profile:vimalmenon"),
        (VIMAL, "medium", 3, "profile:vimalmenon"),
    ],
)
def test_create_story_is_idempotent(store, site, impact, priority, label):
    item = _seed(store, site=site, impact=impact)
    expected = {"identifier": "COM-100"}
    assert asyncio.run(suggestions.create_story_from_suggestion("s1")) == expected
    assert asyncio.run(suggestions.create_story_from_suggestion("s1")) == expected
    suggestions.issue_client.create_issue.assert_awaited_once_with(
        item["title"],
        f"{item['detail']}\n\nPage: {item['page_url']}\n\nAgent: seo",
        priority,
        labels=[label],
    )
    assert store["s1"]["status"] == "story_created"
    assert store["s1"]["story_identifier"] == "COM-100"
    assert store["s1"]["updated_at"] != item["updated_at"]
    suggestions.put_item.assert_awaited_once()


def test_create_story_requires_an_identifier_before_updating(store):
    _seed(store)
    suggestions.issue_client.create_issue.return_value = {}
    with pytest.raises(UpstreamError, match="missing an identifier"):
        asyncio.run(suggestions.create_story_from_suggestion("s1"))
    suggestions.put_item.assert_not_awaited()


def test_dismiss_is_idempotent(store):
    item = _seed(store)
    out = asyncio.run(suggestions.dismiss_suggestion("s1"))
    assert out == asyncio.run(suggestions.dismiss_suggestion("s1"))
    assert out["status"] == store["s1"]["status"] == "dismissed"
    assert out["updated_at"] != item["updated_at"]
    assert set(out) == FIELDS
    suggestions.put_item.assert_awaited_once()


@pytest.mark.parametrize(
    "action", [suggestions.create_story_from_suggestion, suggestions.dismiss_suggestion]
)
def test_actions_reject_unknown_suggestions(store, action):
    with pytest.raises(suggestions.SuggestionNotFoundError):
        asyncio.run(action("missing"))
    suggestions.put_item.assert_not_awaited()
    suggestions.issue_client.create_issue.assert_not_awaited()
