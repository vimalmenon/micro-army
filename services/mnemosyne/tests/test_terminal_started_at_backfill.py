"""Unit tests for terminal-state started_at backfill from child stories."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

from service import _derive_started_at_from_children, logger


def _connection(parent_started_at=None):
    updates = []

    def execute(sql, params=()):
        cursor = MagicMock()
        if sql.startswith("SELECT started_at"):
            cursor.fetchone.return_value = {"started_at": parent_started_at}
        elif sql.startswith("UPDATE issues SET started_at"):
            updates.append(params)
        return cursor

    conn = AsyncMock()
    conn.execute = MagicMock(side_effect=execute)
    return conn, updates


def test_terminal_transition_sets_started_at_to_min_child_started_at():
    conn, updates = _connection(None)
    children = [
        {"id": "COM-2", "started_at": "2026-12-18T10:30:00+00:00"},
        {"id": "COM-3", "started_at": "2026-12-18T08:00:00+00:00"},
        {"id": "COM-4", "started_at": "2026-12-18T09:15:00+00:00"},
    ]

    async def fn():
        _derive_started_at_from_children(conn, "COM-1", children)

    asyncio.run(fn())

    assert updates == [("2026-12-18T08:00:00+00:00", "COM-1")]


def test_terminal_transition_does_not_overwrite_existing_started_at():
    conn, updates = _connection("2026-12-18T07:00:00+00:00")
    children = [
        {"id": "COM-2", "started_at": "2026-12-18T08:00:00+00:00"},
        {"id": "COM-3", "started_at": "2026-12-18T09:00:00+00:00"},
    ]

    async def fn():
        _derive_started_at_from_children(conn, "COM-1", children)

    asyncio.run(fn())

    assert updates == []
    conn.execute.assert_called_once_with(
        "SELECT started_at FROM issues WHERE id=?", ("COM-1",)
    )


def test_terminal_transition_with_no_started_children_leaves_started_at_null():
    conn, updates = _connection(None)
    children = [
        {"id": "COM-2", "started_at": None},
        {"id": "COM-3", "started_at": ""},
        None,
    ]

    async def fn():
        _derive_started_at_from_children(conn, "COM-1", children)

    asyncio.run(fn())

    assert updates == []
    conn.execute.assert_called_once_with(
        "SELECT started_at FROM issues WHERE id=?", ("COM-1",)
    )


def test_terminal_transition_lookup_failure_is_fail_soft():
    conn = AsyncMock()
    conn.execute = MagicMock(side_effect=RuntimeError("lookup failed"))
    children = [{"id": "COM-2", "started_at": "2026-12-18T08:00:00+00:00"}]

    async def fn():
        _derive_started_at_from_children(conn, "COM-1", children)

    with patch.object(logger, "error") as log_error:
        asyncio.run(fn())

    log_error.assert_called_once()
    conn.execute.assert_called_once_with(
        "SELECT started_at FROM issues WHERE id=?", ("COM-1",)
    )
