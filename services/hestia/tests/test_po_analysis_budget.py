import asyncio
import logging
from contextlib import nullcontext
from unittest.mock import AsyncMock, patch

import po


def _backlog(story_count):
    return [
        {
            "identifier": f"COM-{149 + i}",
            "title": f"S{i}",
            "parent": "COM-146",
            "state": "Ready",
            "priority": 2,
        }
        for i in range(story_count)
    ]


def _run_suggest_next(story_count, limit=None, caplog=None):
    backlog = _backlog(story_count)
    capture = (
        caplog.at_level(logging.WARNING, logger="po")
        if caplog is not None
        else nullcontext()
    )
    with (
        capture,
        patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
        patch("po.list_story_features", new=AsyncMock(return_value={})),
        patch(
            "po.generate_text",
            new=AsyncMock(return_value="Pick COM-149 next because..."),
        ),
        patch("po.analysis_for_story", new=AsyncMock(return_value=None)),
        patch("po.get_active_focus_area", new=AsyncMock(return_value=None)),
        patch("po.get_focus", new=AsyncMock(return_value=None)),
        patch("po.oracle_focus", new=AsyncMock(return_value={})),
        patch("po.get_allocations", new=AsyncMock(return_value=None)),
    ):
        if limit is None:
            return asyncio.run(po.suggest_next())
        return asyncio.run(po.suggest_next(limit=limit))


def test_analysis_call_counter_tracks_and_warns_above_top_n(caplog):
    po.reset_analysis_call_count()
    analysis = AsyncMock(return_value=None)
    with caplog.at_level(logging.WARNING, logger="po"), patch(
        "po.analysis_for_story", new=analysis
    ):
        for index in range(6):
            asyncio.run(po._analysis_for_story_counted({"identifier": f"COM-{index}"}))

    assert po.get_analysis_call_count() == 6
    assert analysis.await_count == 6
    warnings = [message for message in caplog.messages if "budget" in message]
    assert len(warnings) == 1
    assert "called 6 times in one refresh" in warnings[0]
    assert "budget 5" in warnings[0]


def test_analysis_call_counter_resets_between_refreshes(caplog):
    po.reset_analysis_call_count()
    with caplog.at_level(logging.WARNING, logger="po"), patch(
        "po.analysis_for_story", new=AsyncMock(return_value=None)
    ):
        for index in range(6):
            asyncio.run(po._analysis_for_story_counted({"identifier": f"COM-{index}"}))

    assert po.get_analysis_call_count() == 6
    assert any(
        "called 6 times in one refresh" in message for message in caplog.messages
    )

    caplog.clear()
    result = _run_suggest_next(2, limit=2, caplog=caplog)

    assert po.get_analysis_call_count() == 2
    assert not any("budget" in message for message in caplog.messages)
    assert len(result["backlog"]) == 2


def test_default_limit_refresh_gates_analysis_within_budget(caplog):
    result = _run_suggest_next(7, caplog=caplog)

    assert po.get_analysis_call_count() == 5
    assert not any("budget" in message for message in caplog.messages)
    assert len(result["backlog"]) == 5
