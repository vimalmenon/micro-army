"""Tests for sprint burn-down calculations."""

import asyncio
from datetime import date, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from po import burn_down, compute_burndown_rate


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


def _point(day: str, finished: int) -> dict:
    return {
        "date": day,
        "remaining": 0,
        "ideal": 0.0,
        "created": 0,
        "finished": finished,
    }


def test_eta_rate_uses_last_seven_days_when_window_is_long_enough():
    points = [
        _point("2026-01-01", 100),
        _point("2026-01-02", 100),
        _point("2026-01-03", 100),
        _point("2026-01-04", 0),
        _point("2026-01-05", 0),
        _point("2026-01-06", 1),
        _point("2026-01-07", 1),
        _point("2026-01-08", 2),
        _point("2026-01-09", 2),
        _point("2026-01-10", 1),
    ]

    rate, basis = compute_burndown_rate(points)

    assert rate == 1.0
    assert basis == "last_7_days"


def test_eta_rate_uses_full_seven_days_at_the_boundary():
    points = [_point(f"2026-01-{day:02d}", 1) for day in range(1, 8)]

    rate, basis = compute_burndown_rate(points)

    assert rate == 1.0
    assert basis == "last_7_days"


def test_eta_rate_falls_back_to_full_window_when_shorter_than_seven_days():
    points = [
        _point("2026-01-01", 2),
        _point("2026-01-02", 0),
        _point("2026-01-03", 1),
    ]

    rate, basis = compute_burndown_rate(points)

    assert rate == 1.0
    assert basis == "full_window"
    assert basis != "last_7_days"


def test_eta_rate_is_zero_when_there_are_no_finished_points():
    assert compute_burndown_rate(
        [_point("2026-01-01", 0), _point("2026-01-02", 0)]
    ) == (
        0.0,
        "full_window",
    )
    assert compute_burndown_rate([{"date": "2026-01-01"}]) == (0.0, "full_window")
    assert compute_burndown_rate([]) == (0.0, "full_window")
    assert compute_burndown_rate(None) == (0.0, "full_window")


def test_eta_rate_tolerates_malformed_finished_values():
    points = [
        {"date": "2026-01-01", "finished": "not-a-number"},
        _point("2026-01-02", 2),
    ]

    rate, basis = compute_burndown_rate(points)

    assert rate == 1.0
    assert basis == "full_window"


@pytest.mark.parametrize(("story_age", "window_age"), [(10, 10), (45, 30), (None, 14)])
def test_default_burndown_window(story_age, window_age):
    today = date.today()
    created = (today - timedelta(days=story_age)).isoformat() if story_age else None
    backlog = [{"identifier": "COM-1", "state": "Todo", "created_at": created}]
    with (
        patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
        patch("po.list_story_specs", new=AsyncMock(return_value=[])),
    ):
        result = asyncio.run(burn_down())

    assert result["start"] == (today - timedelta(days=window_age)).isoformat()
    assert result["end"] == today.isoformat()
    assert [point["date"] for point in result["points"]] == [
        (today - timedelta(days=age)).isoformat() for age in range(window_age, -1, -1)
    ]


def test_burndown_one_week_window():
    today = date.today()
    start = today - timedelta(days=6)
    backlog = [
        {
            "identifier": "COM-1",
            "state": "Todo",
            "created_at": (start - timedelta(days=3)).isoformat(),
        },
        {"identifier": "COM-2", "state": "Done", "created_at": start.isoformat()},
    ]
    specs = [{"identifier": "COM-2", "completed_at": today.isoformat()}]
    with (
        patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
        patch("po.list_story_specs", new=AsyncMock(return_value=specs)),
    ):
        result = asyncio.run(burn_down(start=f" {start.isoformat()} "))

    assert result["start"] == start.isoformat()
    assert result["end"] == today.isoformat()
    assert (result["total"], result["completed"], result["remaining"]) == (2, 1, 1)
    points = result["points"]
    assert [point["date"] for point in points] == [
        (start + timedelta(days=i)).isoformat() for i in range(7)
    ]
    assert [point["ideal"] for point in points] == [2, 1.67, 1.33, 1, 0.67, 0.33, 0]
    assert [point["remaining"] for point in points] == [2, 2, 2, 2, 2, 2, 1]
    assert [point["created"] for point in points] == [1, 0, 0, 0, 0, 0, 0]
    assert [point["finished"] for point in points] == [0, 0, 0, 0, 0, 0, 1]
    assert result["rate_basis"] == "last_7_days"
    assert result["projected_days_to_finish"] == 7
    assert result["projected_finish_date"] == (today + timedelta(days=7)).isoformat()


def test_burndown_clamps_start_to_90_days_back():
    today = date.today()
    backlog = [{"identifier": "COM-1", "state": "Todo"}]
    with (
        patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
        patch("po.list_story_specs", new=AsyncMock(return_value=[])),
    ):
        result = asyncio.run(burn_down(start=(today - timedelta(days=120)).isoformat()))

    assert result["start"] == (today - timedelta(days=90)).isoformat()
    assert result["end"] == today.isoformat()
    assert [point["date"] for point in result["points"]] == [
        (today - timedelta(days=age)).isoformat() for age in range(90, -1, -1)
    ]


def test_burndown_today_start_and_past_end_yield_one_point():
    today = date.today()
    backlog = [{"identifier": "COM-1", "state": "Todo"}]
    with (
        patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
        patch("po.list_story_specs", new=AsyncMock(return_value=[])),
    ):
        result = asyncio.run(burn_down(start=today, end=today - timedelta(days=2)))

    assert result["start"] == result["end"] == today.isoformat()
    assert [point["date"] for point in result["points"]] == [today.isoformat()]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("start", "not-a-date"),
        ("start", "20260101"),
        ("start", "2026-01-01T00:00:00"),
        ("end", "not-a-date"),
    ],
)
def test_burndown_rejects_bad_dates_before_fetching_backlog(field, value):
    with (
        patch("po.get_backlog", new=AsyncMock(return_value=[])) as backlog,
        patch("po.list_story_specs", new=AsyncMock(return_value=[])) as specs,
    ):
        with pytest.raises(ValueError, match=rf"{field}.*YYYY-MM-DD"):
            asyncio.run(burn_down(**{field: value}))

    backlog.assert_not_awaited()
    specs.assert_not_awaited()


@pytest.mark.parametrize("field", ["start", "end"])
def test_burndown_rejects_future_dates_before_fetching_backlog(field):
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    with (
        patch("po.get_backlog", new=AsyncMock(return_value=[])) as backlog,
        patch("po.list_story_specs", new=AsyncMock(return_value=[])) as specs,
    ):
        with pytest.raises(ValueError, match=rf"{field}.*future"):
            asyncio.run(burn_down(**{field: tomorrow}))

    backlog.assert_not_awaited()
    specs.assert_not_awaited()
