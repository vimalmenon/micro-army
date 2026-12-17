"""Tests for story state transitions."""

import asyncio
from unittest.mock import AsyncMock, patch

import po
import pytest
from athena_client import UpstreamError
from po import NotReadyError, create_story, decide_next, pick_story, transition_story


def _ready_backlog() -> list[dict]:
    return [
        {
            "identifier": "COM-1",
            "title": "T",
            "state": "Backlog",
            "description": "## 2. Acceptance Criteria\nAC\n## 3. Test Plan\nTests",
            "parent": "COM-0",
            "priority": 2,
        }
    ]


def test_transition_story_moves_to_ready():
    with (
        patch(
            "po._ensure_editable",
            new=AsyncMock(return_value={"title": "T", "state": "Backlog"}),
        ),
        patch("po.get_backlog", new=AsyncMock(return_value=_ready_backlog())),
        patch("po._load_story_specs_item", new=AsyncMock(return_value={})),
        patch("po.update_state", new=AsyncMock()) as update_state,
        patch("po._audit", new=AsyncMock()),
    ):
        result = asyncio.run(transition_story("COM-1", "Ready"))

    assert result == {"identifier": "COM-1", "state": "Ready"}
    update_state.assert_awaited_once_with("COM-1", "Ready")


def test_transition_to_ready_rejects_unready_story():
    story = {
        "identifier": "COM-1",
        "title": "T",
        "state": "Backlog",
        "description": "",
        "parent": None,
        "priority": None,
    }
    with (
        patch(
            "po._ensure_editable",
            new=AsyncMock(return_value={"title": "T", "state": "Backlog"}),
        ),
        patch("po.get_backlog", new=AsyncMock(return_value=[story])),
        patch("po._load_story_specs_item", new=AsyncMock(return_value={})),
        patch("po.update_state", new=AsyncMock()) as update_state,
        pytest.raises(po.NotReadyError, match="unmet requirements"),
    ):
        asyncio.run(transition_story("COM-1", "Ready"))

    update_state.assert_not_awaited()


def test_transition_to_ready_accepts_ready_story():
    with (
        patch(
            "po._ensure_editable",
            new=AsyncMock(return_value={"title": "T", "state": "Backlog"}),
        ),
        patch("po.get_backlog", new=AsyncMock(return_value=_ready_backlog())),
        patch("po._load_story_specs_item", new=AsyncMock(return_value={})),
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


@pytest.mark.parametrize("state", ["Bogus", "Done"])
def test_transition_story_rejects_unsupported_state(state):
    with patch("po.update_state", new=AsyncMock()) as update_state:
        with pytest.raises(UpstreamError):
            asyncio.run(transition_story("COM-1", state))

    update_state.assert_not_awaited()


def test_transition_story_rejects_terminal_story():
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
        patch(
            "po.get_issue",
            new=AsyncMock(return_value={"title": "T", "state": "In Progress"}),
        ),
        patch(
            "po.get_item_strict",
            new=AsyncMock(return_value={"acceptance_criteria": "AC"}),
        ),
        patch("po.get_backlog", new=AsyncMock(return_value=_ready_backlog())),
        patch("po.update_item_fields", new=AsyncMock()),
        patch("po.update_state", new=AsyncMock()) as update_state,
        patch("po._audit", new=AsyncMock()),
    ):
        result = asyncio.run(transition_story("COM-1", state))

    assert result == {"identifier": "COM-1", "state": state}
    update_state.assert_awaited_once_with("COM-1", state)


@pytest.mark.parametrize(
    "current, criteria, error",
    [
        ("Ready", "AC", "story must be In Progress"),
        ("In Progress", "", "acceptance criteria are required"),
    ],
)
def test_transition_to_review_rejects_unready_stories(current, criteria, error):
    with (
        patch(
            "po.get_issue", new=AsyncMock(return_value={"title": "T", "state": current})
        ),
        patch(
            "po.get_item_strict",
            new=AsyncMock(return_value={"acceptance_criteria": criteria}),
        ),
        patch("po.update_state", new=AsyncMock()) as update_state,
        pytest.raises(UpstreamError, match=error),
    ):
        asyncio.run(transition_story("COM-1", "In Review"))
    update_state.assert_not_awaited()


def test_transition_story_propagates_update_state_failure():
    update_state = AsyncMock(side_effect=UpstreamError("boom"))
    with (
        patch(
            "po._ensure_editable",
            new=AsyncMock(return_value={"title": "T", "state": "Backlog"}),
        ),
        patch("po.get_backlog", new=AsyncMock(return_value=_ready_backlog())),
        patch("po._load_story_specs_item", new=AsyncMock(return_value={})),
        patch("po.update_state", new=update_state),
        patch("po._audit", new=AsyncMock()) as audit,
    ):
        with pytest.raises(UpstreamError, match="boom"):
            asyncio.run(transition_story("COM-1", "Ready"))

    update_state.assert_awaited_once_with("COM-1", "Ready")
    audit.assert_not_awaited()


@pytest.mark.parametrize(
    "state, error",
    [
        ("Bogus", "unsupported intake state"),
        (" in REVIEW ", "In Review cannot be used as an intake state"),
    ],
)
def test_create_story_rejects_unsupported_intake_state(state, error):
    with (
        patch(
            "po.review_and_refine_story",
            new=AsyncMock(return_value={"description": "d"}),
        ) as refine,
        patch(
            "po.create_issue",
            new=AsyncMock(return_value={"identifier": "COM-1"}),
        ) as create_issue,
        patch("po.classify_story_on_create", new=AsyncMock()),
        patch("po.update_state", new=AsyncMock()) as update_state,
        patch("po._audit", new=AsyncMock()) as audit,
    ):
        with pytest.raises(UpstreamError, match=error):
            asyncio.run(create_story("T", state=state, acceptance_criteria="AC"))

    refine.assert_not_awaited()
    create_issue.assert_not_awaited()
    update_state.assert_not_awaited()
    audit.assert_not_awaited()


def test_pick_story_rejects_story_failing_definition_of_ready():
    story = {
        "identifier": "COM-1",
        "title": "T",
        "state": "Backlog",
        "description": "",
        "parent": None,
        "priority": None,
    }
    with (
        patch(
            "po._ensure_editable",
            new=AsyncMock(return_value={"title": "T", "state": "Backlog"}),
        ),
        patch("po.get_backlog", new=AsyncMock(return_value=[story])),
        patch("po._load_story_specs_item", new=AsyncMock(return_value={})),
        patch("po.update_state", new=AsyncMock()) as update_state,
        pytest.raises(NotReadyError),
    ):
        asyncio.run(pick_story("COM-1"))

    update_state.assert_not_awaited()


def test_create_story_accepts_active_intake_state(split_store):
    with (
        patch(
            "po.review_and_refine_story",
            new=AsyncMock(
                return_value={"description": _ready_backlog()[0]["description"]}
            ),
        ),
        patch(
            "po.create_issue",
            new=AsyncMock(return_value={"identifier": "COM-1"}),
        ),
        patch("po.classify_story_on_create", new=AsyncMock()),
        patch("po.update_state", new=AsyncMock()) as update_state,
        patch("po._audit", new=AsyncMock()),
    ):
        result = asyncio.run(
            create_story("T", priority=2, parent_id="COM-0", state="Ready")
        )

    update_state.assert_awaited_once_with("COM-1", "Ready")
    assert result["state"] == "Ready"


def test_create_story_rejects_unready_draft_before_persisting():
    with (
        patch("po.review_and_refine_story", new=AsyncMock(return_value={})),
        patch("po.create_issue", new=AsyncMock()) as create,
        patch("po.classify_story_on_create", new=AsyncMock()) as classify,
        pytest.raises(NotReadyError, match="Story breakdown"),
    ):
        asyncio.run(create_story("Unready main story", state="Ready"))
    create.assert_not_awaited()
    classify.assert_not_awaited()


def test_decide_next_pick_swallows_definition_of_ready_rejection():
    with (
        patch(
            "po._ensure_editable",
            new=AsyncMock(
                side_effect=NotReadyError(
                    "story is not ready; unmet requirements: Sized — ..."
                )
            ),
        ),
        patch("po.update_state", new=AsyncMock()) as update_state,
        patch("po.record_decision", new=AsyncMock()),
    ):
        result = asyncio.run(decide_next("COM-1", "T", "pick"))

    assert result["decision"] == "pick"
    update_state.assert_not_awaited()
