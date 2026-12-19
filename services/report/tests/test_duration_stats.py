import inspect
from datetime import datetime, timedelta, timezone

from duration_stats import (
    compute_duration_stats,
    duration_statistics,
    duration_stats,
)


def _iso(hours: float) -> str:
    base = datetime(2026, 12, 18, tzinfo=timezone.utc)
    return (base + timedelta(hours=hours)).isoformat()


def test_duration_stats_signature_and_documented_return_shape():
    assert callable(compute_duration_stats)
    assert duration_statistics is compute_duration_stats
    assert duration_stats is compute_duration_stats
    signature = inspect.signature(compute_duration_stats)
    assert signature.return_annotation != inspect.Signature.empty
    doc = compute_duration_stats.__doc__ or ""
    for key in (
        "median_grooming_duration",
        "mean_grooming_duration",
        "median_cycle_duration",
        "mean_cycle_duration",
        "None",
    ):
        assert key in doc


def test_duration_stats_valid_timestamps_median_and_mean():
    records = [
        {
            "grooming_started_at": _iso(0),
            "grooming_completed_at": _iso(2),
            "started_at": _iso(0),
            "completed_at": _iso(4),
        },
        {
            "grooming_started_at": _iso(0),
            "grooming_completed_at": _iso(4),
            "started_at": _iso(0),
            "completed_at": _iso(8),
        },
        {
            "grooming_started_at": _iso(0),
            "grooming_completed_at": _iso(6),
            "started_at": _iso(0),
            "completed_at": _iso(12),
        },
    ]
    result = compute_duration_stats(records)
    assert result == {
        "median_grooming_duration": 4 * 3600,
        "mean_grooming_duration": 4 * 3600,
        "median_cycle_duration": 8 * 3600,
        "mean_cycle_duration": 8 * 3600,
    }


def test_duration_stats_malformed_timestamps_fail_soft_with_none():
    records = [
        {"grooming_started_at": "bad", "grooming_completed_at": "bad"},
        {"grooming_started_at": None, "grooming_completed_at": _iso(1)},
        {"started_at": _iso(0), "completed_at": 12345},
        "not-a-mapping",
    ]
    result = compute_duration_stats(records)
    assert result == {
        "median_grooming_duration": None,
        "mean_grooming_duration": None,
        "median_cycle_duration": None,
        "mean_cycle_duration": None,
    }


def test_duration_stats_singleton_and_explicit_pairs_fail_soft():
    single = [{"grooming_started_at": _iso(0), "grooming_completed_at": _iso(1)}]
    assert compute_duration_stats(single)["median_grooming_duration"] is None
    assert compute_duration_stats(single)["mean_grooming_duration"] is None
    result = compute_duration_stats(
        grooming_pairs=[("bad", _iso(1)), (_iso(0), _iso(2)), (_iso(0), _iso(4))],
        cycle_pairs=[(None, None)],
    )
    assert result["median_grooming_duration"] == 3 * 3600
    assert result["mean_grooming_duration"] == 3 * 3600
    assert result["median_cycle_duration"] is None
