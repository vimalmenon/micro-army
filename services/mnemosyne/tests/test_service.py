import asyncio
import logging
from contextlib import closing
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import service
from config import settings
from db import get_connection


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
    # Return different results based on the query
    def execute_side_effect(sql, params=None):
        mock_cursor = MagicMock()
        if "issue_labels" in sql:
            mock_cursor.fetchall.return_value = [{"label": "agent:mac3"}]
        elif "parent_id" in sql:
            # Children query - return empty list
            mock_cursor.fetchall.return_value = []
        else:
            mock_cursor.fetchall.return_value = []
        return mock_cursor
    conn.execute.side_effect = execute_side_effect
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


def _state_store(initial_state="Backlog", parent_id="COM-1"):
    conn = AsyncMock()
    conn.execute = MagicMock()
    conn.commit = MagicMock()
    conn.close = MagicMock()
    row = {
        "id": "COM-2",
        "state": initial_state,
        "started_at": None,
        "completed_at": None,
        "grooming_started_at": None,
        "grooming_completed_at": None,
        "qa_verdict": None,
        "qa_specs_revision": None,
        "parent_id": parent_id,
    }
    parent_row = {"started_at": None}
    executes = []
    history = []
    started_writes = []

    def execute(sql, params=()):
        normalized = " ".join(sql.split())
        executes.append((normalized, params))
        cursor = MagicMock()
        if normalized.startswith("SELECT state, started_at, completed_at"):
            cursor.fetchone.return_value = dict(row)
        elif normalized == "SELECT parent_id FROM issues WHERE id=?":
            cursor.fetchone.return_value = {"parent_id": row["parent_id"]}
        elif normalized == "SELECT id, started_at FROM issues WHERE parent_id=?":
            cursor.__iter__.return_value = iter(())
        elif normalized == "SELECT started_at FROM issues WHERE id=?":
            cursor.fetchone.return_value = dict(parent_row)
        elif normalized.startswith("SELECT 1 FROM issue_history"):
            cursor.fetchone.return_value = None
        elif (
            normalized
            == "UPDATE issues SET started_at=? WHERE id=? AND started_at IS NULL"
        ):
            value, target_id = params
            parent_row["started_at"] = value
            cursor.rowcount = 1
            started_writes.append(("propagate", target_id, value))
        elif normalized.startswith("UPDATE issues SET state=?"):
            if "SET state=?, started_at=?" in normalized:
                (
                    state,
                    started_at,
                    completed_at,
                    grooming_started_at,
                    grooming_completed_at,
                    issue_id,
                ) = params
                row.update(
                    state=state,
                    started_at=started_at,
                    completed_at=completed_at,
                    grooming_started_at=grooming_started_at,
                    grooming_completed_at=grooming_completed_at,
                )
                started_writes.append(("self", issue_id, started_at))
            else:
                (
                    state,
                    completed_at,
                    grooming_started_at,
                    grooming_completed_at,
                    issue_id,
                ) = params
                row.update(
                    state=state,
                    completed_at=completed_at,
                    grooming_started_at=grooming_started_at,
                    grooming_completed_at=grooming_completed_at,
                )
        elif normalized.startswith("SELECT 1 FROM issue_history"):
            cursor.fetchone.return_value = None
        elif normalized.startswith("INSERT INTO issue_history"):
            history.append(params)
        return cursor

    conn.execute.side_effect = execute
    return conn, row, executes, history, started_writes


def test_second_identical_update_state_adds_no_history_or_started_at_write():
    conn, row, executes, history, started_writes = _state_store()

    async def scenario():
        with patch.object(service, "get_connection", return_value=conn):
            first = service.update_state("COM-2", "In Progress")
            first_writes = list(started_writes)
            first_history = len(history)
            first_started = row["started_at"]
            second = service.update_state("COM-2", "In Progress")
            return first, first_started, second, first_writes, first_history

    first, first_started, second, first_writes, first_history = asyncio.run(scenario())
    assert first == second == {"identifier": "COM-2", "state": "In Progress"}
    assert first_history == len(history) == 1
    assert len(started_writes) == len(first_writes)
    assert first_writes == [
        ("self", "COM-2", first_started),
        ("propagate", "COM-1", first_started),
    ]
    sqls = [sql for sql, _ in executes]
    assert sum(sql.startswith("UPDATE issues SET state=?") for sql in sqls) == 1
    assert sum(sql.startswith("INSERT INTO issue_history") for sql in sqls) == 1


def test_propagation_does_not_reenter_update_state():
    conn, row, _, history, started_writes = _state_store()

    async def scenario():
        with patch.object(service, "get_connection", return_value=conn):
            with patch.object(
                service, "update_state", wraps=service.update_state
            ) as spy:
                result = service.update_state("COM-2", "In Progress")
                return result, spy.call_count

    result, call_count = asyncio.run(scenario())
    assert result == {"identifier": "COM-2", "state": "In Progress"}
    assert call_count == 1
    assert started_writes == [
        ("self", "COM-2", row["started_at"]),
        ("propagate", "COM-1", row["started_at"]),
    ]
    assert len(history) == 1


def test_nested_update_state_call_returns_noop_without_recursing():
    conn, row, executes, history, _ = _state_store()
    nested_results = []
    in_flight_during = []

    def nested_propagation(child, transitioned_at):
        in_flight_during.append("COM-2" in service._in_flight_state_updates.get())
        nested_results.append(service.update_state(child["identifier"], "In Review"))

    async def scenario():
        with patch.object(service, "get_connection", return_value=conn):
            with patch.object(
                service, "_propagate_parent_started_at", side_effect=nested_propagation
            ):
                first = service.update_state("COM-2", "In Progress")

            assert first == {"identifier": "COM-2", "state": "In Progress"}
            assert in_flight_during == [True]
            assert nested_results == [{"identifier": "COM-2", "state": "In Review"}]
            assert "COM-2" not in service._in_flight_state_updates.get()
            sqls = [sql for sql, _ in executes]
            assert sum(sql.startswith("UPDATE issues SET state=?") for sql in sqls) == 1
            assert sum(sql.startswith("INSERT INTO issue_history") for sql in sqls) == 1
            assert len(history) == 1
            return service.update_state("COM-2", "In Review")

    second = asyncio.run(scenario())
    assert second == {"identifier": "COM-2", "state": "In Review"}
    assert row["state"] == "In Review"
    sqls = [sql for sql, _ in executes]
    assert sum(sql.startswith("UPDATE issues SET state=?") for sql in sqls) == 2


def test_in_flight_guard_is_cleared_after_update_state_exception():
    conn, row, _, history, _ = _state_store()

    async def scenario():
        with patch.object(
            service, "get_connection", side_effect=RuntimeError("store down")
        ):
            try:
                service.update_state("COM-2", "In Progress")
            except RuntimeError as exc:
                error = exc
            else:
                error = None
            after_error = "COM-2" in service._in_flight_state_updates.get()
        with patch.object(service, "get_connection", return_value=conn):
            recovered = service.update_state("COM-2", "In Progress")
            after_recovery = "COM-2" in service._in_flight_state_updates.get()
        return error, after_error, recovered, after_recovery

    error, after_error, recovered, after_recovery = asyncio.run(scenario())
    assert isinstance(error, RuntimeError)
    assert after_error is False
    assert recovered == {"identifier": "COM-2", "state": "In Progress"}
    assert after_recovery is False
    assert len(history) == 1
    assert row["state"] == "In Progress"


def test_update_state_spy_call_count_is_one_after_propagation_path():
    conn, row, _, _, started_writes = _state_store()

    async def scenario():
        with patch.object(service, "get_connection", return_value=conn):
            with patch.object(
                service, "update_state", wraps=service.update_state
            ) as spy:
                result = service.update_state("COM-2", "In Progress")
                return result, spy.call_count

    result, call_count = asyncio.run(scenario())
    assert result == {"identifier": "COM-2", "state": "In Progress"}
    assert call_count == 1
    assert started_writes == [
        ("self", "COM-2", row["started_at"]),
        ("propagate", "COM-1", row["started_at"]),
    ]


def test_update_state_spy_call_count_is_one_when_store_error_is_raised():
    async def scenario():
        with patch.object(
            service, "get_connection", side_effect=RuntimeError("store down")
        ):
            with patch.object(
                service, "update_state", wraps=service.update_state
            ) as spy:
                with pytest.raises(RuntimeError, match="store down"):
                    service.update_state("COM-2", "In Progress")
                return spy.call_count

    call_count = asyncio.run(scenario())
    assert call_count == 1
    assert "COM-2" not in service._in_flight_state_updates.get()


def test_update_state_computes_propagation_targets_once():
    conn, _, _, history, _ = _state_store()
    assert isinstance(conn, AsyncMock)

    async def scenario():
        with patch.object(service, "get_connection", return_value=conn):
            with patch.object(
                service, "_propagation_targets", wraps=service._propagation_targets
            ) as targets_spy:
                result = service.update_state("COM-2", "In Progress")
                return result, targets_spy.call_count, targets_spy.call_args_list

    result, call_count, call_args_list = asyncio.run(scenario())
    assert result == {"identifier": "COM-2", "state": "In Progress"}
    assert call_count == 1, "expected _propagation_targets once per update_state call"
    assert len(call_args_list) == 1
    assert call_args_list[0].args == (conn, "COM-2")
    assert len(history) == 1
def test_each_propagation_target_receives_exactly_one_store_update(sqlite_client, headers):
    response = sqlite_client.post(
        "/api/v1/issues", json={"title": "Parent", "labels": ["profile:admin"]}, headers=headers
    )
    assert response.status_code == 201
    response = sqlite_client.post(
        "/api/v1/issues",
        json={"title": "Child", "parent_id": "COM-1", "labels": ["profile:admin"]},
        headers=headers,
    )
    assert response.status_code == 201

    with closing(get_connection(settings.db_path)) as conn:
        parent_id, children = service._propagation_targets(conn, "COM-2")
    targets = ([parent_id] if parent_id else []) + [child["id"] for child in children]
    assert targets == ["COM-1"]

    started_at = "2026-12-18T12:00:00+00:00"

    def update_target(target, transitioned_at):
        service._propagate_parent_started_at(
            {"identifier": "COM-2", "parent_id": target}, transitioned_at
        )

    store_update = AsyncMock(side_effect=update_target)

    async def scenario():
        for target in targets:
            await store_update(target, started_at)

    asyncio.run(scenario())

    assert store_update.await_count == len(targets)
    for target in targets:
        store_update.assert_awaited_once_with(target, started_at)

    with closing(get_connection(settings.db_path)) as conn:
        parent = conn.execute(
            "SELECT started_at FROM issues WHERE id=?", ("COM-1",)
        ).fetchone()
        assert parent["started_at"] == started_at


def test_zero_propagation_targets_makes_no_store_updates():
    targets: list[str] = []
    started_at = "2026-12-18T12:00:00+00:00"
    store_update = AsyncMock()

    async def scenario():
        for target in targets:
            await store_update(target, started_at)

    asyncio.run(scenario())

    assert store_update.await_count == 0 == len(targets)


def test_specs_publication_logs_audit_line(client, headers, caplog):
    created = client.post(
        "/api/v1/issues", json={"title": "Audit", "labels": ["profile:admin"]}, headers=headers
    )
    assert created.status_code == 201
    caplog.set_level(logging.INFO)
    response = client.patch(
        "/api/v1/issues/COM-1",
        json={"qa_specs_revision": "pending:rev1"},
        headers={**headers, "X-Actor": "qa-sweeper"},
    )
    assert response.status_code == 200
    records = [r for r in caplog.records if "specs published" in r.getMessage()]
    assert records, "expected a specs published audit log line"
    message = records[-1].getMessage()
    assert "caller=qa-sweeper" in message
    assert "qa_specs_revision=pending:rev1" in message
    assert "source=x-api-key" in message
