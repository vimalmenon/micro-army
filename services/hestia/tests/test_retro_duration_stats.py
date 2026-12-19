from datetime import datetime, timedelta, timezone

from retro import compute_duration_stats, duration_stats


def _iso(hours: float) -> str:
    base = datetime(2026, 12, 18, tzinfo=timezone.utc)
    return (base + timedelta(hours=hours)).isoformat()


def test_compute_duration_stats_multi_sample_median_and_mean():
    records = [
        {
            "grooming_started_at": _iso(0),
            "grooming_completed_at": _iso(1),
            "started_at": _iso(0),
            "completed_at": _iso(2),
        },
        {
            "grooming_started_at": _iso(0),
            "grooming_completed_at": _iso(3),
            "started_at": _iso(0),
            "completed_at": _iso(6),
        },
        {
            "grooming_started_at": _iso(0),
            "grooming_completed_at": _iso(5),
            "started_at": _iso(0),
            "completed_at": _iso(10),
        },
    ]
    result = compute_duration_stats(records)
    assert result["grooming_median"] == 3 * 3600
    assert result["grooming_mean"] == 3 * 3600
    assert result["cycle_median"] == 6 * 3600
    assert result["cycle_mean"] == 6 * 3600
    assert result["grooming"] == {"median": 3 * 3600, "mean": 3 * 3600}
    assert result["cycle"] == {"median": 6 * 3600, "mean": 6 * 3600}
    assert duration_stats is compute_duration_stats


def test_compute_duration_stats_empty_and_single_sample_return_none():
    assert compute_duration_stats([]) == {
        "grooming": {"median": None, "mean": None},
        "cycle": {"median": None, "mean": None},
        "grooming_median": None,
        "grooming_mean": None,
        "cycle_median": None,
        "cycle_mean": None,
    }
    single = [{"grooming_started_at": _iso(0), "grooming_completed_at": _iso(2)}]
    result = compute_duration_stats(single)
    assert result["grooming_median"] is None
    assert result["grooming_mean"] is None
    assert result["cycle_median"] is None


def test_compute_duration_stats_skips_missing_and_unparseable_endpoints():
    records = [
        {"grooming_started_at": _iso(0), "grooming_completed_at": "not-a-date"},
        {"grooming_started_at": None, "grooming_completed_at": _iso(2)},
        {"started_at": _iso(0), "completed_at": None},
        {"grooming_started_at": _iso(0), "grooming_completed_at": _iso(2)},
        {"grooming_started_at": _iso(0), "grooming_completed_at": _iso(4)},
    ]
    result = compute_duration_stats(records)
    assert result["grooming_median"] == 3 * 3600
    assert result["grooming_mean"] == 3 * 3600
    assert result["cycle"] == {"median": None, "mean": None}


def test_compute_duration_stats_explicit_pairs_and_z_suffix():
    result = compute_duration_stats(
        grooming_pairs=[
            ("2026-12-18T00:00:00Z", "2026-12-18T01:00:00Z"),
            ("2026-12-18T00:00:00Z", "2026-12-18T03:00:00Z"),
        ],
        cycle_pairs=[("bad", "2026-12-18T01:00:00Z")],
    )
    assert result["grooming_median"] == 2 * 3600
    assert result["grooming_mean"] == 2 * 3600
    assert result["cycle_median"] is None
