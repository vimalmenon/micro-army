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


def test_duration_stats_none_durations_and_empty_records_return_none():
    expected = {
        "median_grooming_duration": None,
        "mean_grooming_duration": None,
        "median_cycle_duration": None,
        "mean_cycle_duration": None,
    }

    assert compute_duration_stats([{}]) == expected
    assert compute_duration_stats(()) == expected
    assert (
        compute_duration_stats(
            [
                {
                    "grooming_started_at": None,
                    "grooming_completed_at": None,
                    "started_at": None,
                    "completed_at": None,
                }
            ]
        )
        == expected
    )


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


# Terminal transition parent started_at derivation tests.
from unittest.mock import AsyncMock, MagicMock, Mock, patch  # noqa: E402

_MNEMOSYNE_SRC = Path(__file__).resolve().parents[2] / "mnemosyne" / "src"
_REPO_ROOT = Path(__file__).resolve().parents[3]
_saved_path = list(sys.path)
_pre_modules = set(sys.modules)
_pre_models = sys.modules.pop("models", None)
sys.path.insert(0, str(_REPO_ROOT))
sys.path.insert(0, str(_MNEMOSYNE_SRC))
_service_spec = importlib.util.spec_from_file_location(
    "mnemosyne_service_for_report_tests", _MNEMOSYNE_SRC / "service.py"
)
assert _service_spec is not None and _service_spec.loader is not None
mnemosyne_service = importlib.util.module_from_spec(_service_spec)
sys.modules[_service_spec.name] = mnemosyne_service
_service_spec.loader.exec_module(mnemosyne_service)
sys.path[:] = _saved_path
for _name in list(sys.modules):
    if _name not in _pre_modules and _name != _service_spec.name:
        del sys.modules[_name]
if _pre_models is not None:
    sys.modules["models"] = _pre_models


def _derive_conn(started_at):
    updates = []

    def execute(sql, params=()):
        cursor = MagicMock()
        if sql.startswith("SELECT started_at"):
            cursor.fetchone.return_value = {"started_at": started_at}
        elif sql.startswith("UPDATE issues SET started_at"):
            updates.append(params)
        return cursor

    conn = MagicMock()
    conn.execute = MagicMock(side_effect=execute)
    return conn, updates


async def _run_derive(conn, children, identifier="COM-1"):
    mnemosyne_service._derive_started_at_from_children(conn, identifier, children)


def test_terminal_transition_parent_started_at_is_min_child_started_at():
    conn, updates = _derive_conn(None)
    children = [
        {"id": "COM-2", "started_at": "2026-12-18T09:30:00+00:00"},
        {"id": "COM-3", "started_at": "2026-12-18T08:00:00+00:00"},
        {"id": "COM-4", "started_at": "2026-12-18T09:00:00+00:00"},
        {"id": "COM-5", "started_at": None},
    ]

    asyncio.run(_run_derive(conn, children))

    assert updates == [("2026-12-18T08:00:00+00:00", "COM-1")]


@pytest.mark.parametrize(
    "invalid_started_at",
    [123, {"bad": "value"}, ["2026-12-18T09:00:00+00:00"]],
)
def test_terminal_transition_invalid_child_timestamp_fails_soft(invalid_started_at):
    conn, updates = _derive_conn(None)
    children = [
        {"id": "COM-2", "started_at": "2026-12-18T09:30:00+00:00"},
        {"id": "COM-3", "started_at": invalid_started_at},
    ]

    with patch.object(mnemosyne_service.logger, "error") as error:
        asyncio.run(_run_derive(conn, children))

    assert updates == []
    error.assert_called_once()
    assert conn.execute.call_count == 1


@pytest.mark.parametrize("value", [None, "", "   "])
def test_terminal_transition_blank_or_missing_timestamps_are_ignored(value):
    conn, updates = _derive_conn(None)
    children = [
        {"id": "COM-2", "started_at": value},
        {"id": "COM-3", "started_at": "2026-12-18T10:00:00+00:00"},
    ]

    asyncio.run(_run_derive(conn, children))

    assert updates == [("2026-12-18T10:00:00+00:00", "COM-1")]


@pytest.fixture
def mnemosyne_conn(monkeypatch):
    old_path = list(sys.path)
    sys.path.insert(0, str(_REPO_ROOT))
    sys.path.insert(0, str(_MNEMOSYNE_SRC))
    try:
        import sqlite3
        from contextlib import closing

        db_module = importlib.import_module("db")
    finally:
        sys.path[:] = old_path
    monkeypatch.setattr(mnemosyne_service.settings, "store_backend", "sqlite")
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.row_factory = sqlite3.Row
        conn.executescript(db_module.SCHEMA)
        connection = Mock(wraps=conn, close=Mock())
        with patch.object(mnemosyne_service, "get_connection", return_value=connection):
            yield conn


@pytest.mark.parametrize("new_state", ["In Progress", "In Review"])
def test_child_transition_sets_parent_started_at(mnemosyne_conn, new_state):
    parent_id = mnemosyne_service.create_issue("Parent")["identifier"]
    child_id = mnemosyne_service.create_issue("Child", parent_id=parent_id)["identifier"]
    query = "SELECT id, started_at FROM issues"
    assert dict(mnemosyne_conn.execute(query))[parent_id] is None

    transition = AsyncMock(side_effect=mnemosyne_service.update_state)
    asyncio.run(transition(child_id, new_state))

    started_at = dict(mnemosyne_conn.execute(query))
    assert started_at[parent_id] is not None
    assert started_at[parent_id] == started_at[child_id]


def test_parent_started_at_not_overwritten_when_non_null(mnemosyne_conn):
    parent_id = mnemosyne_service.create_issue("Parent")["identifier"]
    child_id = mnemosyne_service.create_issue("Child", parent_id=parent_id)["identifier"]
    fixed = "2026-12-19T10:00:00+00:00"
    mnemosyne_conn.execute(
        "UPDATE issues SET started_at=? WHERE id=?", (fixed, parent_id)
    )
    mnemosyne_conn.commit()

    transition = AsyncMock(side_effect=mnemosyne_service.update_state)
    asyncio.run(transition(child_id, "In Progress"))

    started_at = dict(mnemosyne_conn.execute("SELECT id, started_at FROM issues"))
    assert started_at[parent_id] == fixed
    assert started_at[child_id] is not None


def test_missing_parent_transition_does_not_raise(mnemosyne_conn, caplog):
    child_id = mnemosyne_service.create_issue("Orphan child", parent_id="COM-999")[
        "identifier"
    ]

    transition = AsyncMock(side_effect=mnemosyne_service.update_state)
    with caplog.at_level("ERROR", logger=mnemosyne_service.logger.name):
        asyncio.run(transition(child_id, "In Progress"))
    assert not caplog.records

    child = mnemosyne_conn.execute(
        "SELECT state, started_at FROM issues WHERE id=?", (child_id,)
    ).fetchone()
    assert child["state"] == "In Progress"
    assert child["started_at"] is not None
    assert mnemosyne_conn.execute(
        "SELECT id FROM issues WHERE id='COM-999'"
    ).fetchone() is None


def test_duration_stats_empty_sample_list_returns_none_without_zero_division():
    result = compute_duration_stats([])
    assert result == {
        "median_grooming_duration": None,
        "mean_grooming_duration": None,
        "median_cycle_duration": None,
        "mean_cycle_duration": None,
    }
    assert all(value is None for value in result.values())

    empty_pairs = compute_duration_stats(grooming_pairs=[], cycle_pairs=[])
    assert empty_pairs == {
        "median_grooming_duration": None,
        "mean_grooming_duration": None,
        "median_cycle_duration": None,
        "mean_cycle_duration": None,
    }
    assert all(value is None for value in empty_pairs.values())


def test_duration_stats_skips_absent_cycle_timestamps():
    """Compute grooming stats when both cycle timestamps are absent."""
    records = [
        {"grooming_started_at": _iso(0), "grooming_completed_at": _iso(1)},
        {"grooming_started_at": _iso(0), "grooming_completed_at": _iso(2)},
    ]

    result = compute_duration_stats(records)

    assert result["median_cycle_duration"] is None
    assert result["mean_cycle_duration"] is None
    assert result["median_grooming_duration"] == 1.5 * 3600
    assert result["mean_grooming_duration"] == 1.5 * 3600


def test_duration_stats_skips_none_cycle_start():
    """Skip incomplete cycle pairs with an explicit None start."""
    records = [
        {"started_at": None, "completed_at": _iso(2)},
        {"started_at": None, "completed_at": _iso(4)},
    ]

    result = compute_duration_stats(records)

    assert result["median_cycle_duration"] is None
    assert result["mean_cycle_duration"] is None


def test_duration_stats_reads_cycle_start_added_after_creation():
    """Use cycle starts added to the records before the call."""
    records = [{"completed_at": _iso(2)}, {"completed_at": _iso(4)}]
    for record in records:
        record["started_at"] = _iso(0)

    result = compute_duration_stats(records)

    assert result["median_cycle_duration"] == 3 * 3600
    assert result["mean_cycle_duration"] == 3 * 3600


def test_duration_stats_skips_empty_grooming_starts():
    result = compute_duration_stats(
        [
            {"grooming_started_at": "", "grooming_completed_at": _iso(2)},
            {"grooming_started_at": "", "grooming_completed_at": _iso(4)},
        ]
    )

    assert result["median_grooming_duration"] is None
    assert result["mean_grooming_duration"] is None


def test_duration_stats_accepts_zulu_timestamps():
    result = compute_duration_stats(
        grooming_pairs=[
            (_iso(0).replace("+00:00", "Z"), _iso(2)),
            (_iso(0), _iso(4).replace("+00:00", "Z")),
        ]
    )

    assert result["median_grooming_duration"] == 3.0 * 3600
    assert result["mean_grooming_duration"] == 3.0 * 3600


def test_duration_stats_accepts_datetime_endpoints():
    start = datetime(2026, 12, 18, tzinfo=timezone.utc)
    result = compute_duration_stats(
        grooming_pairs=[
            (start, start + timedelta(hours=1)),
            (start, start + timedelta(hours=2)),
        ]
    )

    assert result["median_grooming_duration"] == 1.5 * 3600
    assert result["mean_grooming_duration"] == 1.5 * 3600


def test_duration_stats_computes_valid_explicit_cycle_pairs():
    result = compute_duration_stats(cycle_pairs=[(_iso(0), _iso(2)), (_iso(1), _iso(5))])

    assert result["median_cycle_duration"] == 3.0 * 3600
    assert result["mean_cycle_duration"] == 3.0 * 3600
    assert result["median_grooming_duration"] is None
    assert result["mean_grooming_duration"] is None
