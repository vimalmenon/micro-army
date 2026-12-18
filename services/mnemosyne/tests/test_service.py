import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import service


def _row(grooming_started_at=None, grooming_completed_at=None):
    return {
        "id": "COM-7",
        "title": "Grooming timestamps",
        "description": "",
        "created_at": "2026-12-17T09:00:00+00:00",
        "created_by": "elara",
        "started_at": None,
        "completed_at": None,
        "grooming_started_at": grooming_started_at,
        "grooming_completed_at": grooming_completed_at,
        "state": "In Progress",
        "priority": 2,
        "assignee": None,
        "parent_id": None,
        "url": None,
        "qa_verdict": None,
        "qa_findings": None,
        "qa_evidence": "[]",
        "qa_reviewed_at": None,
        "qa_reviewer": None,
        "qa_submission_token": None,
        "qa_specs_revision": None,
    }


def _conn():
    conn = AsyncMock()
    conn.execute = MagicMock()
    conn.execute.return_value.fetchall.return_value = [{"label": "agent:mac3"}]
    return conn


async def _row_to_dict(row):
    conn = _conn()
    return await asyncio.to_thread(service.build_issue_dict, conn, row)


def test_row_to_dict_exposes_populated_grooming_timestamps():
    started = "2026-12-18T09:00:00+00:00"
    completed = "2026-12-18T09:30:00+00:00"
    row = _row(grooming_started_at=started, grooming_completed_at=completed)
    result = asyncio.run(_row_to_dict(row))

    assert "grooming_started_at" in result
    assert "grooming_completed_at" in result
    assert result["grooming_started_at"] == started
    assert result["grooming_completed_at"] == completed
    assert result["identifier"] == "COM-7"
    assert result["labels"] == ["agent:mac3"]


def test_row_to_dict_exposes_null_grooming_timestamps():
    result = asyncio.run(_row_to_dict(_row()))

    assert "grooming_started_at" in result
    assert "grooming_completed_at" in result
    assert result["grooming_started_at"] is None
    assert result["grooming_completed_at"] is None


def test_row_to_dict_preserves_other_timestamps():
    row = _row()
    row["started_at"] = "2026-12-18T10:00:00+00:00"
    row["completed_at"] = "2026-12-18T11:00:00+00:00"
    result = asyncio.run(_row_to_dict(row))

    assert result["started_at"] == row["started_at"]
    assert result["completed_at"] == row["completed_at"]
    assert result["grooming_started_at"] is None
    assert result["grooming_completed_at"] is None


def _derive_conn(started_at):
    conn = AsyncMock()
    updates = []

    def execute(sql, params):
        cursor = MagicMock()
        if sql.startswith("SELECT started_at"):
            cursor.fetchone.return_value = {"started_at": started_at}
        elif sql.startswith("UPDATE issues SET started_at"):
            updates.append(params)
        return cursor

    conn.execute = MagicMock(side_effect=execute)
    return conn, updates


async def _derive(conn, children, identifier="COM-1"):
    service._derive_started_at_from_children(conn, identifier, children)


def test_terminal_transition_sets_null_started_at_to_min_child_started_at():
    conn, updates = _derive_conn(None)
    children = [
        {"id": "COM-2", "started_at": "2026-12-18T09:30:00+00:00"},
        {"id": "COM-3", "started_at": "2026-12-18T09:00:00+00:00"},
        {"id": "COM-4", "started_at": None},
        None,
        {"id": "COM-5", "started_at": ""},
    ]

    asyncio.run(_derive(conn, children))

    assert updates == [("2026-12-18T09:00:00+00:00", "COM-1")]


def test_terminal_transition_does_not_overwrite_existing_started_at():
    conn, updates = _derive_conn("2026-12-18T08:00:00+00:00")
    children = [
        {"id": "COM-2", "started_at": "2026-12-18T09:30:00+00:00"},
        {"id": "COM-3", "started_at": "2026-12-18T09:00:00+00:00"},
    ]

    asyncio.run(_derive(conn, children))

    assert not updates
    conn.execute.assert_called_once_with(
        "SELECT started_at FROM issues WHERE id=?", ("COM-1",)
    )


def test_terminal_transition_with_empty_children_is_soft_noop():
    conn, updates = _derive_conn(None)

    asyncio.run(_derive(conn, []))

    assert not updates
    conn.execute.assert_called_once_with(
        "SELECT started_at FROM issues WHERE id=?", ("COM-1",)
    )


def test_terminal_transition_with_all_null_child_timestamps_is_soft_noop():
    conn, updates = _derive_conn(None)
    children = [
        {"id": "COM-2", "started_at": None},
        {"id": "COM-3", "started_at": None},
    ]

    asyncio.run(_derive(conn, children))

    assert not updates
    conn.execute.assert_called_once_with(
        "SELECT started_at FROM issues WHERE id=?", ("COM-1",)
    )


def test_terminal_transition_child_lookup_errors_are_logged_softly():
    conn, _ = _derive_conn(None)
    conn.execute.side_effect = RuntimeError("boom")

    with patch.object(service.logger, "error") as error:
        asyncio.run(_derive(conn, [{"id": "COM-2", "started_at": None}]))

    error.assert_called_once()
    conn.execute.assert_called_once_with(
        "SELECT started_at FROM issues WHERE id=?", ("COM-1",)
    )
