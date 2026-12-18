"""Tests for sprint burn-down calculations."""

import asyncio

from datetime import date, timedelta
from unittest.mock import AsyncMock, patch

from po import burn_down


def test_empty_backlog_returns_empty():
    with (
        patch("po.get_backlog", new=AsyncMock(return_value=[])),
        patch("po.list_story_specs", new=AsyncMock(return_value=[])),
    ):
        result = asyncio.run(burn_down())

    assert result["empty"] is True
    assert result["points"] == []


def test_burndown_counts_remaining_and_ideal():
    today = date.today()
    backlog = [
        {
            "identifier": "COM-1",
            "state": "Todo",
            "parent": None,
            "created_at": (today - timedelta(days=5)).isoformat(),
        },
        {
            "identifier": "COM-2",
            "state": "In Progress",
            "parent": None,
            "created_at": (today - timedelta(days=4)).isoformat(),
        },
        {
            "identifier": "COM-3",
            "state": "Todo",
            "parent": None,
            "created_at": (today - timedelta(days=3)).isoformat(),
        },
        {
            "identifier": "COM-4",
            "state": "Done",
            "parent": None,
            "created_at": (today - timedelta(days=6)).isoformat(),
        },
    ]
    specs = [
        {
            "identifier": "COM-1",
            "started_at": (today - timedelta(days=5)).isoformat(),
            "completed_at": None,
        },
        {
            "identifier": "COM-2",
            "started_at": (today - timedelta(days=4)).isoformat(),
            "completed_at": None,
        },
        {
            "identifier": "COM-3",
            "started_at": (today - timedelta(days=3)).isoformat(),
            "completed_at": None,
        },
        {
            "identifier": "COM-4",
            "started_at": (today - timedelta(days=6)).isoformat(),
            "completed_at": (today - timedelta(days=1)).isoformat(),
        },
    ]

    with (
        patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
        patch("po.list_story_specs", new=AsyncMock(return_value=specs)),
    ):
        result = asyncio.run(burn_down())

    assert result["total"] == 4
    assert result["completed"] == 1
    assert result["remaining"] == 3
    assert result["points"][0]["remaining"] == 4
    assert result["points"][-1]["remaining"] == 3
    assert abs(result["points"][-1]["ideal"]) < 0.01
    assert all(0 <= point["remaining"] <= 4 for point in result["points"])


def test_burndown_counts_created_and_finished():
    today = date.today()
    active_created = (today - timedelta(days=3)).isoformat()
    done_created = (today - timedelta(days=2)).isoformat()
    done_finished = (today - timedelta(days=1)).isoformat()
    backlog = [
        {
            "identifier": "COM-1",
            "state": "In Progress",
            "parent": None,
            "created_at": active_created,
        },
        {
            "identifier": "COM-2",
            "state": "Done",
            "parent": None,
            "created_at": done_created,
        },
    ]
    specs = [
        {
            "identifier": "COM-2",
            "started_at": f"{done_finished}T00:00:00Z",
            "completed_at": f"{done_finished}T23:59:59Z",
        },
    ]

    with (
        patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
        patch("po.list_story_specs", new=AsyncMock(return_value=specs)),
    ):
        result = asyncio.run(burn_down())

    assert {
        point["date"]: (point["created"], point["finished"])
        for point in result["points"]
    } == {
        active_created: (1, 0),
        done_created: (1, 0),
        done_finished: (0, 1),
        today.isoformat(): (0, 0),
    }


def test_epics_are_excluded_from_scope():
    backlog = [
        {
            "identifier": "COM-10",
            "state": "Todo",
            "parent": None,
            "created_at": date.today().isoformat(),
        },
        {
            "identifier": "COM-11",
            "state": "Todo",
            "parent": "COM-10",
            "created_at": date.today().isoformat(),
        },
    ]

    with (
        patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
        patch("po.list_story_specs", new=AsyncMock(return_value=[])),
    ):
        result = asyncio.run(burn_down())

    assert result["total"] == 1


def test_burndown_eta_uses_last_7_day_rate_and_ceil():
    today = date.today()
    start = (today - timedelta(days=14)).isoformat()
    yesterday = (today - timedelta(days=1)).isoformat()
    backlog = [
        {"identifier": f"COM-{i}", "state": state, "created_at": start}
        for i, state in enumerate(("Done", "Done", "Done", "Todo"), start=1)
    ]
    specs = [
        {"identifier": f"COM-{i}", "completed_at": completed_at}
        for i, completed_at in enumerate((start, yesterday, yesterday), start=1)
    ]

    with (
        patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
        patch("po.list_story_specs", new=AsyncMock(return_value=specs)),
    ):
        result = asyncio.run(burn_down())

    assert result["remaining"] == 1
    assert result["projected_days_to_finish"] == 4
    assert result["projected_finish_date"] == (today + timedelta(days=4)).isoformat()
    assert result["rate_basis"] == "last_7_days"
