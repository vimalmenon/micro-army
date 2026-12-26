"""COM-42: SEO agent outcome recording and self-improvement digest visibility.

End-to-end: create SEO suggestion → accept/dismiss → outcome recorded →
SEO agent appears in self-improvement summary even without digest state or lessons.
"""

import asyncio
import json
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import agent_self_improvement as si
import pytest
import site_suggestions as suggestions


HOME = "home.completeautomate.com"
VIMAL = "vimalmenon.com"
ROOT = suggestions.SITES[HOME]
ROW = {
    "page_url": ROOT,
    "title": "Improve the homepage",
    "detail": "Add a primary CTA.",
}


@pytest.fixture
def suggestions_store(monkeypatch):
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
        AsyncMock(return_value={"identifier": "COM-999"}),
    )
    return items


@pytest.fixture
def outcomes_store(monkeypatch):
    outcomes = []

    async def record_outcome(agent_id, source, signal, evidence="", **kwargs):
        outcomes.append(
            {
                "agent_id": agent_id,
                "source": source,
                "signal": signal,
                "evidence": evidence,
                "timestamp": kwargs.get("timestamp", "2026-12-25T10:00:00+00:00"),
            }
        )
        return outcomes[-1]

    async def list_outcomes(**kwargs):
        return list(outcomes)

    monkeypatch.setattr(suggestions, "record_outcome", record_outcome)
    monkeypatch.setattr(si, "list_outcomes", list_outcomes)
    return outcomes


def _seed_suggestion(store, *, agent="seo", status="new", id_="s1"):
    store[id_] = {
        **ROW,
        "app": "site-suggestions",
        "id": id_,
        "site": HOME,
        "agent": agent,
        "category": "SEO",
        "impact": "high",
        "status": status,
        "story_identifier": None,
        "created_at": "2026-12-25T09:00:00+00:00",
        "updated_at": "2026-12-25T09:00:00+00:00",
    }
    return store[id_]


def test_seo_dismiss_records_outcome(suggestions_store, outcomes_store):
    _seed_suggestion(suggestions_store)

    result = asyncio.run(suggestions.dismiss_suggestion("s1"))

    assert result["status"] == "dismissed"
    assert len(outcomes_store) == 1
    outcome = outcomes_store[0]
    assert outcome["agent_id"] == "seo"
    assert outcome["signal"] == "rejected"
    assert outcome["source"] == "s1"


def test_seo_accept_records_outcome(suggestions_store, outcomes_store):
    _seed_suggestion(suggestions_store)

    result = asyncio.run(suggestions.create_story_from_suggestion("s1"))

    assert result["identifier"] == "COM-999"
    assert len(outcomes_store) == 1
    outcome = outcomes_store[0]
    assert outcome["agent_id"] == "seo"
    assert outcome["signal"] == "accepted"
    assert outcome["source"] == "s1"


def test_seo_accept_persists_outcome_in_agent_outcomes_table(
    suggestions_store, monkeypatch
):
    import agent_outcomes

    get_item = AsyncMock(return_value=None)
    put_item = AsyncMock()
    monkeypatch.setattr(agent_outcomes, "get_item_strict", get_item)
    monkeypatch.setattr(agent_outcomes, "put_item", put_item)

    _seed_suggestion(suggestions_store)
    result = asyncio.run(suggestions.create_story_from_suggestion("s1"))

    assert result["identifier"] == "COM-999"
    put_item.assert_awaited_once()
    args, fields = put_item.await_args
    assert args[0] == "agent-outcomes"
    assert fields["agent_id"] == "seo"
    assert fields["signal"] == "accepted"
    assert fields["source"] == "s1"


def test_seo_create_accept_outcome_end_to_end(suggestions_store, monkeypatch):
    import agent_outcomes

    pages = [{"url": ROOT, "title": "Homepage"}]
    monkeypatch.setattr(
        suggestions.site_review, "crawl_site", AsyncMock(return_value=pages)
    )

    async def generate(prompt, *, system):
        return json.dumps(
            [
                {
                    "title": "Improve homepage meta description",
                    "detail": "Add a meta description tag",
                    "impact": "high",
                    "url": ROOT,
                }
            ]
        )

    monkeypatch.setattr(suggestions, "generate_text", AsyncMock(side_effect=generate))
    get_item = AsyncMock(return_value=None)
    put_item = AsyncMock()
    monkeypatch.setattr(agent_outcomes, "get_item_strict", get_item)
    monkeypatch.setattr(agent_outcomes, "put_item", put_item)

    result = asyncio.run(suggestions.run_site_review(HOME))
    seo_items = [item for item in result["items"] if item["agent"] == "seo"]
    assert seo_items, "SEO suggestion was not created"
    suggestion_id = seo_items[0]["id"]
    assert seo_items[0]["status"] == "new"

    accepted = asyncio.run(suggestions.create_story_from_suggestion(suggestion_id))

    assert accepted["identifier"] == "COM-999"
    put_item.assert_awaited_once()
    args, fields = put_item.await_args
    assert args[0] == "agent-outcomes"
    assert fields["agent_id"] == "seo"
    assert fields["signal"] == "accepted"
    assert fields["source"] == suggestion_id


def test_seo_agent_discovered_from_outcomes_in_summary(docs, monkeypatch):
    """SEO agent with outcomes but no digest state or lessons appears in summary."""
    now = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
    outcomes = [
        {
            "id": "seo-accepted-1",
            "agent_id": "seo",
            "source": "s1",
            "signal": "accepted",
            "timestamp": "2026-12-25T10:00:00+00:00",
            "evidence": "Add meta description",
        },
        {
            "id": "seo-rejected-1",
            "agent_id": "seo",
            "source": "s2",
            "signal": "rejected",
            "timestamp": "2026-12-25T11:00:00+00:00",
            "evidence": "Not relevant",
        },
    ]
    monkeypatch.setattr(si, "list_outcomes", AsyncMock(return_value=outcomes))
    # No digest state or lessons for SEO — only outcomes
    docs[(si.DIGEST_STATE_APP, si.DIGEST_JOB_AGENT)] = {
        "agent_id": si.DIGEST_JOB_AGENT,
        "last_run_at": "2026-12-25T05:00:00+00:00",
        "last_status": "success",
        "last_success_at": "2026-12-25T05:00:00+00:00",
        "last_error": "",
    }

    summary = asyncio.run(si.build_agent_summary(now=now))

    agent_ids = [agent["agent_id"] for agent in summary["agents"]]
    assert "seo" in agent_ids, f"SEO agent not discovered; agents: {agent_ids}"

    seo_agent = next(a for a in summary["agents"] if a["agent_id"] == "seo")
    assert seo_agent["accepted"] == 1
    assert seo_agent["rejected"] == 1
    assert seo_agent["feedback_total"] == 2
    assert seo_agent["acceptance_rate"] == 0.5
    assert seo_agent["total_outcomes"] == 2
    # No digest state or lessons — defaults
    assert seo_agent["digest_success"] is False
    assert seo_agent["digest_last_status"] == "never"
    assert seo_agent["lesson_count"] == 0


@pytest.fixture
def docs(monkeypatch):
    store = {}

    async def get_item(app, key):
        return store.get((app, key))

    async def put_item(app, key, **fields):
        store[(app, key)] = {"app": app, "id": key, **fields}

    async def query_items(app, **kwargs):
        return [doc for (doc_app, _), doc in store.items() if doc_app == app]

    monkeypatch.setattr(si, "get_item", get_item)
    monkeypatch.setattr(si, "put_item", put_item)
    monkeypatch.setattr(si, "query_items", query_items)
    return store
