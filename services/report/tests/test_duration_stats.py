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


# Grooming transition timestamp tests.
import asyncio  # noqa: E402
import importlib.util  # noqa: E402
import sys  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

_ORPHEUS_MODELS_PATH = (
    Path(__file__).resolve().parents[2] / "orpheus" / "src" / "models.py"
)
_spec = importlib.util.spec_from_file_location(
    "orpheus_grooming_models", _ORPHEUS_MODELS_PATH
)
assert _spec is not None and _spec.loader is not None
_orpheus_models = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = _orpheus_models
_spec.loader.exec_module(_orpheus_models)

_TRANSITION_NOW = "2026-12-20T12:00:00+00:00"


async def _apply_transition(
    previous_state, new_state, grooming_started_at, grooming_completed_at
):
    """Apply the timestamp update to an in-memory record (async test case)."""
    updates = _orpheus_models.compute_grooming_timestamps(
        previous_state, new_state, grooming_started_at, grooming_completed_at
    )
    record = {
        "grooming_started_at": grooming_started_at,
        "grooming_completed_at": grooming_completed_at,
    }
    record.update(updates)
    return record


@pytest.mark.parametrize("previous_state", ["Backlog", "Todo", "In Progress"])
def test_entering_grooming_sets_started_at(monkeypatch, previous_state):
    monkeypatch.setattr(_orpheus_models, "_now", lambda: _TRANSITION_NOW)

    record = asyncio.run(_apply_transition(previous_state, "Grooming", None, None))

    assert record["grooming_started_at"] == _TRANSITION_NOW
    assert record["grooming_completed_at"] is None


@pytest.mark.parametrize("new_state", ["Todo", "In Progress", "In Review", "Done"])
def test_leaving_grooming_sets_completed_at(monkeypatch, new_state):
    monkeypatch.setattr(_orpheus_models, "_now", lambda: _TRANSITION_NOW)
    existing_start = "2026-12-19T10:00:00+00:00"

    record = asyncio.run(_apply_transition("Grooming", new_state, existing_start, None))

    assert record["grooming_started_at"] == existing_start
    assert record["grooming_completed_at"] == _TRANSITION_NOW


@pytest.mark.parametrize(
    ("previous_state", "new_state"),
    [
        ("Backlog", "Ready"),
        ("Todo", "In Progress"),
        ("In Review", "Done"),
        ("Grooming", "Grooming"),
    ],
)
def test_unrelated_transitions_leave_grooming_timestamps_unchanged(
    previous_state, new_state
):
    existing_start = "2026-12-19T10:00:00+00:00"
    existing_complete = "2026-12-19T11:00:00+00:00"

    record = asyncio.run(
        _apply_transition(previous_state, new_state, existing_start, existing_complete)
    )

    assert record["grooming_started_at"] == existing_start
    assert record["grooming_completed_at"] == existing_complete
