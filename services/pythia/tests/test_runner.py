import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call

import pytest

import runner


@pytest.fixture
def collector(monkeypatch):
    collector = SimpleNamespace(
        source_name="rss",
        collect=AsyncMock(return_value=[SimpleNamespace(url="u1", source="rss")]),
    )
    monkeypatch.setattr(runner, "get_all_collectors", lambda: [collector])
    monkeypatch.setattr(runner, "lead_exists", AsyncMock(return_value=False))
    monkeypatch.setattr(runner, "score_items", AsyncMock(return_value=[]))
    monkeypatch.setattr(runner, "enrich_leads", AsyncMock(side_effect=lambda leads: leads))
    monkeypatch.setattr(runner, "store_lead", AsyncMock(return_value=True))
    monkeypatch.setattr(runner, "categorize_leads", MagicMock(return_value=([], [])))
    return collector


def test_run_pipeline_happy_path_counts_and_stores_leads(collector):
    new_item = collector.collect.return_value[0]
    duplicate = SimpleNamespace(url="u2", source="rss", collected_at=None)
    collector.collect.return_value.append(duplicate)
    runner.lead_exists.side_effect = [False, True]
    hot = SimpleNamespace(state="discovery", enriched_at=None)
    warm = SimpleNamespace(state="discovery", enriched_at=None)
    leads = [hot, warm]
    runner.score_items.return_value = leads

    async def enrich_leads(scored):
        hot.enriched_at = datetime.now(timezone.utc)
        return scored

    runner.enrich_leads.side_effect = enrich_leads
    runner.categorize_leads.return_value = ([hot], [warm])

    result = asyncio.run(runner.run_pipeline())

    assert result == {
        "scanned": 1,
        "scored": 2,
        "enriched": 1,
        "new_leads": 2,
        "hot": 1,
        "warm": 1,
        "cold": -1,  # The mocked scorer returns more leads than items scanned.
        "errors": 0,
    }
    assert runner.lead_exists.await_args_list == [call("u1", "rss"), call("u2", "rss")]
    runner.score_items.assert_awaited_once_with([new_item])
    runner.enrich_leads.assert_awaited_once_with(leads)
    assert runner.store_lead.await_args_list == [call(hot), call(warm)]
    runner.categorize_leads.assert_called_once_with(leads)
    assert datetime.fromisoformat(new_item.collected_at).utcoffset() == timedelta(0)
    assert duplicate.collected_at is None


def test_run_pipeline_no_new_items_returns_early(collector):
    collector.collect.return_value = []

    result = asyncio.run(runner.run_pipeline())

    assert result["scanned"] == 0
    runner.score_items.assert_not_awaited()
    runner.store_lead.assert_not_awaited()


def test_run_pipeline_no_scored_leads_returns_early(collector):
    result = asyncio.run(runner.run_pipeline())

    assert result["scanned"] == 1
    assert result["scored"] == 0
    runner.enrich_leads.assert_not_awaited()
    runner.store_lead.assert_not_awaited()


def test_run_pipeline_collector_and_store_failures_increment_errors(collector, monkeypatch):
    broken = SimpleNamespace(source_name="broken", collect=AsyncMock(side_effect=RuntimeError("boom")))
    monkeypatch.setattr(runner, "get_all_collectors", lambda: [broken, collector])
    lead = SimpleNamespace(state="discovery", enriched_at=None)
    runner.score_items.return_value = [lead]
    runner.store_lead.return_value = False

    result = asyncio.run(runner.run_pipeline())

    assert result["errors"] == 2
    assert result["new_leads"] == 0
    runner.store_lead.assert_awaited_once_with(lead)


def test_run_pipeline_caps_leads_at_1000(collector):
    leads = [SimpleNamespace(state="discovery", enriched_at=None) for _ in range(1002)]
    runner.score_items.return_value = leads

    result = asyncio.run(runner.run_pipeline())

    assert result["scored"] == 1002
    assert result["new_leads"] == 1000
    assert runner.store_lead.await_count == 1000
    assert runner.store_lead.await_args.args[0] is leads[999]
