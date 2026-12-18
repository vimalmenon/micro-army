import asyncio
from datetime import date, timedelta
from unittest.mock import AsyncMock, patch

from po import burn_down, compute_burndown_rate


def _run_burndown(backlog, specs):
    with (
        patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
        patch("po.list_story_specs", new=AsyncMock(return_value=specs)),
    ):
        return asyncio.run(burn_down())


def _story(identifier, state, created_at, started_at, completed_at=None):
    backlog_item = {
        "identifier": identifier,
        "state": state,
        "parent": None,
        "created_at": created_at.isoformat(),
    }
    spec = {
        "identifier": identifier,
        "started_at": started_at.isoformat(),
        "completed_at": completed_at.isoformat() if completed_at is not None else None,
    }
    return backlog_item, spec


def _done(identifier, start, completed_day):
    return _story(identifier, "Done", start, start, completed_day)


def _active(identifier, start):
    return _story(identifier, "Todo", start, start)


def test_burndown_last_7_day_rate_and_ceil_projection():
    today = date.today()
    start = today - timedelta(days=9)
    last7_start = today - timedelta(days=6)
    collectors = []
    for i in range(7):
        day = last7_start + timedelta(days=i)
        collectors.append(_done(f"COM-{2 * i + 1}", start, day))
        collectors.append(_done(f"COM-{2 * i + 2}", start, day))
    collectors.append(_done("COM-15", start, start))
    collectors.extend(_active(f"COM-{i}", start) for i in range(16, 19))
    backlog, specs = zip(*collectors)

    result = _run_burndown(backlog, specs)

    assert result["total"] == 18
    assert result["completed"] == 15
    assert result["remaining"] == 3
    assert result["rate_basis"] == "last_7_days"
    assert compute_burndown_rate(result["points"]) == (2.0, "last_7_days")
    assert result["projected_days_to_finish"] == 2
    assert result["projected_finish_date"] == (today + timedelta(days=2)).isoformat()


def test_burndown_full_window_fallback_when_shorter_than_7_days():
    today = date.today()
    start = today - timedelta(days=3)
    collectors = [
        _done(f"COM-{2 * i + j + 1}", start, day)
        for i, day in enumerate((start, today - timedelta(days=2), today))
        for j in range(2)
    ]
    collectors.extend(_active(f"COM-{i}", start) for i in range(7, 11))
    backlog, specs = zip(*collectors)

    result = _run_burndown(backlog, specs)

    assert result["total"] == 10
    assert result["completed"] == 6
    assert result["remaining"] == 4
    assert result["rate_basis"] == "full_window"
    assert compute_burndown_rate(result["points"]) == (1.5, "full_window")
    assert result["projected_days_to_finish"] == 3
    assert result["projected_finish_date"] == (today + timedelta(days=3)).isoformat()


def test_burndown_zero_rate_returns_null_eta():
    today = date.today()
    start = today - timedelta(days=2)
    backlog, specs = zip(_active("COM-1", start), _active("COM-2", start))

    result = _run_burndown(backlog, specs)

    assert result["total"] == 2
    assert result["completed"] == 0
    assert result["remaining"] == 2
    assert result["rate_basis"] == "full_window"
    assert result["projected_days_to_finish"] is None
    assert result["projected_finish_date"] is None


def test_burndown_zero_remaining_returns_null_eta():
    today = date.today()
    start = today - timedelta(days=2)
    backlog, specs = zip(_done("COM-1", start, today), _done("COM-2", start, today))

    result = _run_burndown(backlog, specs)

    assert result["total"] == 2
    assert result["completed"] == 2
    assert result["remaining"] == 0
    assert result["rate_basis"] == "full_window"
    assert compute_burndown_rate(result["points"]) == (2 / 3, "full_window")
    assert result["projected_days_to_finish"] is None
    assert result["projected_finish_date"] is None


def test_burndown_empty_returns_null_eta_fields():
    result = _run_burndown([], [])

    assert result["empty"] is True
    assert result["points"] == []
    assert result["projected_days_to_finish"] is None
    assert result["projected_finish_date"] is None
    assert result["rate_basis"] == "full_window"
