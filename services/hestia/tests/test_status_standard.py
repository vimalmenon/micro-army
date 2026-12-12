import asyncio
from unittest.mock import AsyncMock, patch

import po
import pytest
from athena_client import UpstreamError

CANONICAL_STATES = {
    "Pending",
    "Ready",
    "Blocked",
    "In Progress",
    "Todo",
    "Backlog",
    "Done",
    "Canceled",
    "Duplicate",
    "Archived",
}


def test_status_sets_are_disjoint():
    assert po._ACTIVE_STATES.isdisjoint(po._DONE_STATES)
    assert po._ACTIVE_STATES | po._DONE_STATES == CANONICAL_STATES


def test_legacy_state_map_is_identity():
    for key, value in po.LEGACY_STATE_MAP.items():
        assert key == value
    assert set(po.LEGACY_STATE_MAP.values()) <= CANONICAL_STATES


def test_canonical_set_matches_active_plus_done():
    assert po._ACTIVE_STATES | po._DONE_STATES == CANONICAL_STATES


def test_pick_story_targets_in_progress():
    with (
        patch("po._ensure_editable", new=AsyncMock()),
        patch("po.update_state", new=AsyncMock()) as update_state,
        patch("po._record_story_dates", new=AsyncMock()),
        patch("po._auto_assign_story", new=AsyncMock()),
        patch("po._audit", new=AsyncMock()),
        patch("po.record_decision", new=AsyncMock()),
        patch("po.update_priority", new=AsyncMock()),
        patch("po._now_iso", return_value="2026-01-01T00:00:00+00:00"),
    ):
        result = asyncio.run(po.pick_story("COM-1"))

    update_state.assert_awaited_once_with("COM-1", "In Progress")
    assert result["state"] == "In Progress"


def test_complete_story_targets_done():
    with (
        patch("po._ensure_editable", new=AsyncMock()),
        patch("po.update_state", new=AsyncMock()) as update_state,
        patch("po._record_story_dates", new=AsyncMock()),
        patch("po._auto_assign_story", new=AsyncMock()),
        patch("po._audit", new=AsyncMock()),
        patch("po.record_decision", new=AsyncMock()),
        patch("po.update_priority", new=AsyncMock()),
        patch("po._now_iso", return_value="2026-01-01T00:00:00+00:00"),
    ):
        result = asyncio.run(po.complete_story("COM-1"))

    update_state.assert_awaited_once_with("COM-1", "Done")
    assert result["state"] == "Done"


def test_cancel_story_targets_canceled():
    with (
        patch("po._ensure_editable", new=AsyncMock()),
        patch("po.update_state", new=AsyncMock()) as update_state,
        patch("po._record_story_dates", new=AsyncMock()),
        patch("po._auto_assign_story", new=AsyncMock()),
        patch("po._audit", new=AsyncMock()),
        patch("po.record_decision", new=AsyncMock()),
        patch("po.update_priority", new=AsyncMock()),
    ):
        result = asyncio.run(po.cancel_story("COM-1"))

    update_state.assert_awaited_once_with("COM-1", "Canceled")
    assert result["state"] == "Canceled"


def test_archive_story_targets_archived():
    with (
        patch("po._ensure_editable", new=AsyncMock()),
        patch("po.update_state", new=AsyncMock()) as update_state,
        patch("po._record_story_dates", new=AsyncMock()),
        patch("po._auto_assign_story", new=AsyncMock()),
        patch("po._audit", new=AsyncMock()),
        patch("po.record_decision", new=AsyncMock()),
        patch("po.update_priority", new=AsyncMock()),
    ):
        result = asyncio.run(po.archive_story("COM-1"))

    update_state.assert_awaited_once_with("COM-1", "Archived")
    assert result["state"] == "Archived"


def test_transition_accepts_each_active_state():
    for state in po._ACTIVE_STATES:
        with (
            patch("po._ensure_editable", new=AsyncMock()),
            patch("po.update_state", new=AsyncMock()) as update_state,
            patch("po._record_story_dates", new=AsyncMock()),
            patch("po._auto_assign_story", new=AsyncMock()),
            patch("po._audit", new=AsyncMock()),
            patch("po.record_decision", new=AsyncMock()),
            patch("po.update_priority", new=AsyncMock()),
        ):
            result = asyncio.run(po.transition_story("COM-1", state))

        update_state.assert_awaited_once_with("COM-1", state)
        assert result["state"] == state


def test_transition_rejects_done_and_unknown():
    for state in ("Done", "Canceled", "Bogus"):
        with (
            patch("po._ensure_editable", new=AsyncMock()),
            patch("po.update_state", new=AsyncMock()),
            patch("po._record_story_dates", new=AsyncMock()),
            patch("po._auto_assign_story", new=AsyncMock()),
            patch("po._audit", new=AsyncMock()),
            patch("po.record_decision", new=AsyncMock()),
            patch("po.update_priority", new=AsyncMock()),
        ):
            with pytest.raises(UpstreamError):
                asyncio.run(po.transition_story("COM-1", state))


def test_all_flow_targets_are_in_canonical():
    flow_targets = {"In Progress", "Done", "Canceled", "Archived"}
    assert flow_targets <= CANONICAL_STATES
