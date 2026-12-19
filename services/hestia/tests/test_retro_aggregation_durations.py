"""Test retro duration medians and means with mocked upstream timestamps."""

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import main
import retro


def _iso(hours: float) -> str:
    base = datetime(2026, 12, 18, tzinfo=timezone.utc)
    return (base + timedelta(hours=hours)).isoformat()


def test_retro_aggregation_durations_asserts_median_and_mean_from_mocked_upstream():
    timestamps = [
        {
            "identifier": "COM-1",
            "grooming_started_at": _iso(0),
            "grooming_completed_at": _iso(1),
            "started_at": _iso(0),
            "completed_at": _iso(2),
        },
        {
            "identifier": "COM-2",
            "grooming_started_at": _iso(0),
            "grooming_completed_at": _iso(3),
            "started_at": _iso(0),
            "completed_at": _iso(6),
        },
        {
            "identifier": "COM-3",
            "grooming_started_at": _iso(0),
            "grooming_completed_at": _iso(8),
            "started_at": _iso(0),
            "completed_at": _iso(16),
        },
    ]
    fetch_timestamps = AsyncMock(return_value=timestamps)
    with patch.object(main.mnemosyne_client, "get_issue_timestamps", fetch_timestamps):
        fetched = asyncio.run(main.mnemosyne_client.get_issue_timestamps())

    stats = retro.compute_duration_stats(fetched)
    fetch_timestamps.assert_awaited_once()
    assert stats["grooming_median"] == 3 * 3600
    assert stats["grooming_mean"] == 4 * 3600
    assert stats["cycle_median"] == 6 * 3600
    assert stats["cycle_mean"] == 8 * 3600
    assert stats["grooming"] == {"median": 3 * 3600, "mean": 4 * 3600}
    assert stats["cycle"] == {"median": 6 * 3600, "mean": 8 * 3600}
