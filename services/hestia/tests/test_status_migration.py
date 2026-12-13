"""Tests for legacy story status migration."""

import asyncio
from unittest.mock import AsyncMock, patch

import po
from po import migrate_legacy_states


def test_migrate_legacy_states_is_noop_for_identity_mapping():
    stories = [
        {"identifier": f"COM-{index}", "state": state}
        for index, state in enumerate(
            ["Backlog", "Todo", "In Progress", "Done", "Canceled", "Archived"],
            start=1,
        )
    ]
    with (
        patch("po.get_backlog", new=AsyncMock(return_value=stories)),
        patch("po.update_state", new=AsyncMock()) as update_state,
    ):
        result = asyncio.run(migrate_legacy_states())

    assert result["migrated"] == []
    assert result["unchanged"] == 6
    assert result["unknown"] == []
    update_state.assert_not_awaited()


def test_migrate_legacy_states_reports_unknown_without_dropping():
    stories = [
        {"identifier": "COM-1", "state": "Bogus"},
        {"identifier": "COM-2", "state": "Todo"},
    ]
    with (
        patch("po.get_backlog", new=AsyncMock(return_value=stories)),
        patch("po.update_state", new=AsyncMock()) as update_state,
    ):
        result = asyncio.run(migrate_legacy_states())

    assert {"identifier": "COM-1", "state": "Bogus"} in result["unknown"]
    assert result["unchanged"] == 1
    update_state.assert_not_awaited()


def test_migrate_legacy_states_migrates_when_mapping_differs():
    stories = [{"identifier": "COM-1", "state": "OldTodo"}]
    with (
        patch.dict(po.LEGACY_STATE_MAP, {"OldTodo": "Todo"}),
        patch("po.get_backlog", new=AsyncMock(return_value=stories)),
        patch("po.update_state", new=AsyncMock()) as update_state,
    ):
        result = asyncio.run(migrate_legacy_states())

    update_state.assert_awaited_once_with("COM-1", "Todo")
    assert {
        "identifier": "COM-1",
        "from": "OldTodo",
        "to": "Todo",
    } in result["migrated"]


def test_migrate_legacy_states_returns_legacy_state_mapping():
    with patch("po.get_backlog", new=AsyncMock(return_value=[])):
        result = asyncio.run(migrate_legacy_states())

    assert result["mapping"] == po.LEGACY_STATE_MAP


def test_migrate_legacy_states_reports_canonical_legacy_state_as_unchanged():
    stories = [{"identifier": "COM-1", "state": "Todo"}]
    with patch("po.get_backlog", new=AsyncMock(return_value=stories)):
        result = asyncio.run(migrate_legacy_states())

    assert result["unchanged"] == 1
    assert result["unknown"] == []
    assert result["migrated"] == []
