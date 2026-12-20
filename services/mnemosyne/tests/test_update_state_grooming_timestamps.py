from contextlib import closing

from db import get_connection


def _create_issue(sqlite_client, headers):
    sqlite_client.post(
        "/api/v1/issues",
        json={"title": "Grooming timestamps", "labels": ["profile:admin"]},
        headers=headers,
    ).raise_for_status()


def _transition(sqlite_client, headers, state):
    sqlite_client.post(
        "/api/v1/issues/COM-1/state", json={"state": state}, headers=headers
    ).raise_for_status()


def _grooming_timestamps(sqlite_db_path):
    with closing(get_connection(sqlite_db_path)) as conn:
        row = conn.execute(
            "SELECT grooming_started_at, grooming_completed_at FROM issues WHERE id=?",
            ("COM-1",),
        ).fetchone()
    return row["grooming_started_at"], row["grooming_completed_at"]


def test_entering_grooming_sets_started_at(sqlite_client, headers, sqlite_db_path):
    _create_issue(sqlite_client, headers)
    _transition(sqlite_client, headers, "Grooming")

    started_at, completed_at = _grooming_timestamps(sqlite_db_path)
    assert started_at is not None
    assert completed_at is None


def test_leaving_grooming_sets_completed_at(sqlite_client, headers, sqlite_db_path):
    _create_issue(sqlite_client, headers)
    _transition(sqlite_client, headers, "Grooming")
    original_started_at, _ = _grooming_timestamps(sqlite_db_path)
    assert original_started_at is not None

    _transition(sqlite_client, headers, "Todo")

    started_at, completed_at = _grooming_timestamps(sqlite_db_path)
    assert started_at == original_started_at
    assert completed_at is not None


def test_reentering_grooming_preserves_original_started_at(
    sqlite_client, headers, sqlite_db_path
):
    _create_issue(sqlite_client, headers)
    _transition(sqlite_client, headers, "Grooming")
    original_started_at, _ = _grooming_timestamps(sqlite_db_path)
    assert original_started_at is not None
    _transition(sqlite_client, headers, "Todo")
    _, previous_completed_at = _grooming_timestamps(sqlite_db_path)

    _transition(sqlite_client, headers, "Grooming")

    assert _grooming_timestamps(sqlite_db_path) == (
        original_started_at,
        previous_completed_at,
    )


def test_unrelated_transition_leaves_grooming_timestamps_null(
    sqlite_client, headers, sqlite_db_path
):
    _create_issue(sqlite_client, headers)
    _transition(sqlite_client, headers, "In Progress")

    assert _grooming_timestamps(sqlite_db_path) == (None, None)


def test_same_state_grooming_preserves_timestamps(sqlite_client, headers, sqlite_db_path):
    _create_issue(sqlite_client, headers)
    _transition(sqlite_client, headers, "Grooming")
    original_started_at, _ = _grooming_timestamps(sqlite_db_path)
    assert original_started_at is not None

    _transition(sqlite_client, headers, "Grooming")

    assert _grooming_timestamps(sqlite_db_path) == (original_started_at, None)
