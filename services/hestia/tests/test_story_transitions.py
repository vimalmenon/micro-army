"""Tests for story state transitions."""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

import po
from athena_client import UpstreamError
from po import create_story, transition_story


def test_transition_story_moves_to_ready():
    with (
        patch("po._ensure_editable", new=AsyncMock()),
        patch("po.update_state", new=AsyncMock()) as update_state,
        patch("po._audit", new=AsyncMock()),
    ):
        result = asyncio.run(transition_story("COM-1", "Ready"))

    assert result == {"identifier": "COM-1", "state": "Ready"}
    update_state.assert_awaited_once_with("COM-1", "Ready")


def test_transition_story_moves_to_blocked():
    with (
        patch("po._ensure_editable", new=AsyncMock()),
        patch("po.update_state", new=AsyncMock()) as update_state,
        patch("po._audit", new=AsyncMock()),
    ):
        result = asyncio.run(transition_story("COM-1", "Blocked"))

    assert result == {"identifier": "COM-1", "state": "Blocked"}
    update_state.assert_awaited_once_with("COM-1", "Blocked")


def test_transition_story_moves_to_todo():
    """The 'pick up now' flow lands stories in Todo."""
    with (
        patch("po._ensure_editable", new=AsyncMock()),
        patch("po.update_state", new=AsyncMock()) as update_state,
        patch("po._audit", new=AsyncMock()),
    ):
        result = asyncio.run(transition_story("COM-1", "Todo"))

    assert result == {"identifier": "COM-1", "state": "Todo"}
    update_state.assert_awaited_once_with("COM-1", "Todo")


def test_transition_story_rejects_unknown_state():
    with patch("po.update_state", new=AsyncMock()) as update_state:
        with pytest.raises(UpstreamError):
            asyncio.run(transition_story("COM-1", "Bogus"))

    update_state.assert_not_awaited()


def test_transition_story_rejects_done():
    with (
        patch(
            "po.get_issue",
            new=AsyncMock(
                return_value={
                    "identifier": "COM-1",
                    "title": "X",
                    "state": "Done",
                }
            ),
        ),
        patch("po.update_state", new=AsyncMock()) as update_state,
    ):
        with pytest.raises(UpstreamError):
            asyncio.run(transition_story("COM-1", "Ready"))

    update_state.assert_not_awaited()


@pytest.mark.parametrize("state", sorted(po._ACTIVE_STATES))
def test_transition_story_accepts_every_active_state(state):
    with (
        patch("po._ensure_editable", new=AsyncMock()),
        patch("po.update_state", new=AsyncMock()) as update_state,
        patch("po._audit", new=AsyncMock()),
    ):
        result = asyncio.run(transition_story("COM-1", state))

    assert result == {"identifier": "COM-1", "state": state}
    update_state.assert_awaited_once_with("COM-1", state)


def test_transition_story_propagates_update_state_failure():
    update_state = AsyncMock(side_effect=UpstreamError("boom"))
    with (
        patch("po._ensure_editable", new=AsyncMock()),
        patch("po.update_state", new=update_state),
        patch("po._audit", new=AsyncMock()) as audit,
    ):
        with pytest.raises(UpstreamError):
            asyncio.run(transition_story("COM-1", "Ready"))

    audit.assert_not_awaited()


def test_create_story_rejects_unsupported_intake_state():
    with (
        patch(
            "po.review_and_refine_story",
            new=AsyncMock(return_value={"description": "d"}),
        ),
        patch(
            "po.create_issue",
            new=AsyncMock(return_value={"identifier": "COM-1"}),
        ),
        patch("po.classify_story_on_create", new=AsyncMock()),
        patch("po.update_state", new=AsyncMock()) as update_state,
        patch("po._audit", new=AsyncMock()) as audit,
    ):
        with pytest.raises(UpstreamError):
            asyncio.run(create_story("T", state="Bogus"))

    update_state.assert_not_awaited()
    audit.assert_not_awaited()


def test_create_story_accepts_active_intake_state():
    with (
        patch(
            "po.review_and_refine_story",
            new=AsyncMock(return_value={"description": "d"}),
        ),
        patch(
            "po.create_issue",
            new=AsyncMock(return_value={"identifier": "COM-1"}),
        ),
        patch("po.classify_story_on_create", new=AsyncMock()),
        patch("po.update_state", new=AsyncMock()) as update_state,
        patch("po._audit", new=AsyncMock()),
    ):
        result = asyncio.run(create_story("T", state="Ready"))

    update_state.assert_awaited_once_with("COM-1", "Ready")
    assert result["state"] == "Ready"
