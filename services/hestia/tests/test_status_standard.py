import asyncio
from unittest.mock import AsyncMock, patch

import po
import pytest
from athena_client import UpstreamError

CANONICAL_STATES = {
    "Pending",
    "Grooming",
    "Ready",
    "Blocked",
    "In Progress",
    "In Review",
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


def test_pick_story_targets_ready():
    with (
        patch("po._ensure_editable", new=AsyncMock(return_value={"state": "Backlog"})),
        patch("po._require_ready", new=AsyncMock()),
        patch("po.update_state", new=AsyncMock()) as update_state,
        patch("po._record_story_dates", new=AsyncMock()),
        patch("po._auto_assign_story", new=AsyncMock()),
        patch("po._audit", new=AsyncMock()),
        patch("po.record_decision", new=AsyncMock()),
        patch("po.update_priority", new=AsyncMock()),
        patch("po._now_iso", return_value="2026-01-01T00:00:00+00:00"),
    ):
        result = asyncio.run(po.pick_story("COM-1"))

    update_state.assert_awaited_once_with("COM-1", "Ready")
    assert result["state"] == "Ready"


def test_complete_story_targets_done():
    with (
        patch(
            "po.get_issue",
            new=AsyncMock(return_value={"title": "T", "state": "In Review"}),
        ),
        patch("po.get_item_strict", new=AsyncMock(return_value={"qa_verdict": "pass"})),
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


@pytest.mark.parametrize(
    "state, specs, error",
    [
        ("In Progress", {"qa_verdict": "pass"}, "story must be In Review"),
        ("In Review", {}, "QA sign-off required"),
        ("In Review", {"qa_verdict": "fail"}, "QA sign-off required"),
    ],
)
def test_complete_story_rejects_missing_qa_sign_off(state, specs, error):
    with (
        patch(
            "po.get_issue", new=AsyncMock(return_value={"title": "T", "state": state})
        ),
        patch("po.get_item_strict", new=AsyncMock(return_value=specs)),
        patch("po.update_state", new=AsyncMock()) as update_state,
        pytest.raises(UpstreamError, match=error),
    ):
        asyncio.run(po.complete_story("COM-1"))
    update_state.assert_not_awaited()


def _ready_backlog() -> list[dict]:
    return [
        {
            "identifier": "COM-1",
            "description": "## 2. Acceptance Criteria\nAC\n## 3. Test Plan\nTests",
            "parent": "COM-0",
            "priority": 2,
            "state": "Backlog",
        }
    ]


def test_transition_accepts_each_active_state():
    for state in po._ACTIVE_STATES:
        with (
            patch(
                "po.get_issue",
                new=AsyncMock(return_value={"title": "T", "state": "In Progress"}),
            ),
            patch("po.get_backlog", new=AsyncMock(return_value=_ready_backlog())),
            patch(
                "po.get_item_strict",
                new=AsyncMock(return_value={"acceptance_criteria": "AC"}),
            ),
            patch("po.update_item_fields", new=AsyncMock()),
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
    flow_targets = {"Ready", "Done", "Canceled", "Archived"}
    assert flow_targets <= CANONICAL_STATES
