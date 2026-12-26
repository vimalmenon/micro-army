"""Tests for COM-41: ux-designer outcome recording in self-improvement digest."""

import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import agent_self_improvement as si
import pytest


def _outcome(agent_id, signal, day="2026-12-21", source="s", outcome_id=None):
    return {
        "id": outcome_id or f"{agent_id}-{signal}-{day}-{source}",
        "agent_id": agent_id,
        "source": source,
        "signal": signal,
        "story_id": None,
        "timestamp": f"{day}T10:00:00+00:00",
        "evidence": "evidence",
    }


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


def test_ux_designer_outcomes_count_in_acceptance_rate(docs, monkeypatch):
    """COM-41: UX designer suggestion verification outcomes should count in acceptance rate."""
    now = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
    outcomes = [
        _outcome("ux-designer", "suggestion_verified", "2026-12-20", "a"),
        _outcome("ux-designer", "suggestion_verified", "2026-12-21", "b"),
        _outcome("ux-designer", "suggestion_not_landed", "2026-12-21", "c"),
        _outcome("ux-designer", "suggestion_inconclusive", "2026-12-21", "d"),
    ]
    monkeypatch.setattr(si, "list_outcomes", AsyncMock(return_value=outcomes))

    summary = asyncio.run(si.build_agent_summary(now=now))

    assert summary["agent_count"] == 1
    agent = summary["agents"][0]
    assert agent["agent_id"] == "ux-designer"
    # suggestion_verified counts as accepted (positive)
    assert agent["accepted"] == 2
    # suggestion_not_landed counts as rejected (negative)
    assert agent["rejected"] == 1
    # suggestion_inconclusive is neutral, doesn't count
    assert agent["feedback_total"] == 3
    assert agent["acceptance_rate"] == round(2 / 3, 4)
    assert agent["total_outcomes"] == 4


def test_ux_designer_outcomes_in_history(docs, monkeypatch):
    """COM-41: UX designer outcomes should appear in acceptance history."""
    now = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
    outcomes = [
        _outcome("ux-designer", "suggestion_verified", "2026-12-20", "a"),
        _outcome("ux-designer", "suggestion_not_landed", "2026-12-21", "b"),
    ]
    monkeypatch.setattr(si, "list_outcomes", AsyncMock(return_value=outcomes))

    summary = asyncio.run(si.build_agent_summary(now=now))

    agent = summary["agents"][0]
    assert agent["agent_id"] == "ux-designer"
    assert len(agent["history"]) == 2
    assert agent["history"][0]["date"] == "2026-12-20"
    assert agent["history"][0]["acceptance_rate"] == 1.0
    assert agent["history"][1]["date"] == "2026-12-21"
    assert agent["history"][1]["acceptance_rate"] == 0.0


def test_ux_designer_shows_up_in_digest(docs, monkeypatch):
    """COM-41: UX designer should appear in self-improvement digest when outcomes exist."""
    now = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
    outcomes = [
        _outcome("ux-designer", "suggestion_verified", "2026-12-21", "a"),
    ]
    monkeypatch.setattr(si, "list_outcomes", AsyncMock(return_value=outcomes))

    summary = asyncio.run(si.build_agent_summary(now=now))

    agent_ids = [agent["agent_id"] for agent in summary["agents"]]
    assert "ux-designer" in agent_ids
