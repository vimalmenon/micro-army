"""Tests for conservative backlog cleanup."""

import asyncio
from unittest.mock import AsyncMock, patch

import po
import pytest
from backlog_cleanup import (
    DELETABLE_STATES,
    _candidate_stories,
    _token_overlap_ratio,
    find_duplicate_groups,
    is_deletable,
    plan_cleanup,
    run_cleanup,
)


def _story(
    identifier: str,
    title: str,
    *,
    state: str = "Backlog",
    priority: int = 0,
    parent: str | None = "COM-100",
) -> dict:
    return {
        "identifier": identifier,
        "title": title,
        "description": "",
        "created_at": "",
        "state": state,
        "priority": priority,
        "assignee": None,
        "parent": parent,
        "url": "",
        "labels": [],
    }


def test_token_overlap_ratio():
    assert _token_overlap_ratio("Build secure login flow", "Secure login flow") == 1.0
    assert _token_overlap_ratio("One", "One") == 0.0
    assert _token_overlap_ratio("", "Secure login flow") == 0.0


def test_find_duplicate_groups_filters_states_and_epics():
    backlog = [
        _story("COM-2", "Build secure login flow"),
        _story("COM-3", "Implement secure login flow"),
        _story("COM-4", "Build secure login flow", state="In Progress"),
        _story("COM-5", "Build secure login flow", parent=None),
    ]

    groups = find_duplicate_groups(backlog)

    assert [[story["identifier"] for story in group] for group in groups] == [
        ["COM-2", "COM-3"]
    ]


def test_plan_cleanup_dry_run():
    backlog = [
        _story("COM-10", "Build secure login flow"),
        _story("COM-2", "Implement secure login flow"),
    ]

    result = asyncio.run(plan_cleanup(backlog, "", dry_run=True))

    assert result["deletions_applied"] == 0
    assert result["duplicates"][0]["keep"] == "COM-10"
    assert result["duplicates"][0]["drop"] == ["COM-2"]


def test_plan_cleanup_max_delete_cap():
    backlog = [
        _story("COM-1", "Build secure login flow"),
        _story("COM-2", "Implement secure login flow"),
        _story("COM-3", "Create secure login flow"),
    ]

    result = asyncio.run(plan_cleanup(backlog, "", max_delete=1))

    assert result["aborted"] is True
    assert result["reason"] == "planned deletions exceed max_delete"
    assert result["deletions_applied"] == 0


def test_plan_cleanup_reprioritizes_focus_matches():
    backlog = [
        _story("COM-1", "Improve checkout reliability", priority=3),
        _story("COM-2", "Improve urgent checkout reliability", priority=1),
        _story("COM-3", "Improve reporting dashboard", priority=3),
    ]

    result = asyncio.run(plan_cleanup(backlog, "checkout reliability"))

    assert result["reprioritize"] == [
        {"identifier": "COM-1", "old": 3, "new": 2, "reason": "matches focus"}
    ]


def test_plan_cleanup_non_dry_run_applies_changes():
    backlog = [
        _story("COM-1", "Build secure login flow", priority=3),
        _story("COM-2", "Implement secure login flow", priority=3),
    ]

    with patch(
        "backlog_cleanup.delete_issue",
        new=AsyncMock(return_value={"identifier": "COM-2", "deleted": True}),
    ) as delete, patch(
        "backlog_cleanup.update_priority",
        new=AsyncMock(return_value={}),
    ) as update:
        result = asyncio.run(plan_cleanup(backlog, "secure login", dry_run=False))

    assert result["deletions_applied"] == 1
    assert result["reprioritized_applied"] == 2
    delete.assert_awaited_once_with("COM-2")
    assert update.await_count == 2


def test_run_cleanup_merges_focus_sources():
    with patch(
        "backlog_cleanup.get_backlog",
        new=AsyncMock(return_value=[_story("COM-1", "Unrelated story")]),
    ), patch(
        "backlog_cleanup.get_focus",
        new=AsyncMock(return_value="checkout reliability"),
    ), patch(
        "backlog_cleanup.oracle.oracle_focus",
        new=AsyncMock(return_value={"focus": "login security"}),
    ):
        result = asyncio.run(run_cleanup())

    assert result["dry_run"] is True
    assert result["focus_used"] == "checkout reliability login security"


class TestFocusMatchingPrecision:
    def test_ui_api_com_do_not_match(self):
        backlog = [
            _story("COM-1", "Add empty states across dashboard widgets", priority=3),
            _story("COM-2", "Display UI/UX suggestions", priority=4),
        ]

        result = asyncio.run(
            plan_cleanup(
                backlog,
                "Chatbot UI + API vertical slice at admin.completeautomate.com",
                dry_run=True,
            )
        )

        assert result["reprioritize"] == []

    def test_genuine_topic_match_still_bumps(self):
        story_id = "COM-1"
        backlog = [
            _story(story_id, "Build chatbot conversation history panel", priority=3)
        ]

        result = asyncio.run(
            plan_cleanup(backlog, "chatbot conversation history", dry_run=True)
        )

        assert result["reprioritize"] == [
            {"identifier": story_id, "old": 3, "new": 2, "reason": "matches focus"}
        ]

    def test_single_meaningful_token_not_enough(self):
        backlog = [_story("COM-1", "Build chatbot ideas", priority=3)]

        result = asyncio.run(
            plan_cleanup(backlog, "chatbot conversation history", dry_run=True)
        )

        assert result["reprioritize"] == []


def test_non_deletable_states_are_never_candidates():
    for state in [
        "In Progress",
        "Done",
        "Blocked",
        "Canceled",
        "Archived",
        "Duplicate",
        "Pending",
    ]:
        backlog = [_story(f"COM-{state}", "Story", state=state, parent="COM-1")]
        assert _candidate_stories(backlog) == []

    for state in ["Backlog", "Todo", "Ready"]:
        identifier = f"COM-{state}"
        backlog = [_story(identifier, "Story", state=state, parent="COM-1")]
        candidates = _candidate_stories(backlog)
        assert len(candidates) == 1
        assert candidates[0]["identifier"] == identifier


def test_deletable_states_match_shared_status_standard():
    assert DELETABLE_STATES == {"Backlog", "Todo", "Ready"}
    assert DELETABLE_STATES <= po._ACTIVE_STATES


@pytest.mark.parametrize("state", ["Backlog", "Todo", "Ready"])
def test_is_deletable_for_leaf_state(state):
    assert is_deletable(_story("COM-1", "Story", state=state))


@pytest.mark.parametrize(
    "state", ["In Progress", "Blocked", "Done", "Canceled", "Archived"]
)
def test_is_deletable_rejects_non_deletable_state(state):
    assert not is_deletable(_story("COM-1", "Story", state=state))


def test_is_deletable_rejects_missing_parent():
    assert not is_deletable(_story("COM-1", "Story", parent=None))


def test_is_deletable_rejects_story_with_children():
    assert not is_deletable(_story("COM-1", "Story"), {"COM-1"})


@pytest.mark.parametrize("state", [None, "Unknown"])
def test_is_deletable_rejects_unknown_state(state):
    assert not is_deletable(_story("COM-1", "Story", state=state))


@pytest.mark.parametrize(
    "state", ["In Progress", "Blocked", "Done", "Canceled", "Archived"]
)
def test_non_deletable_state_never_issues_delete(state):
    backlog = [
        _story("COM-1", "Build secure login flow", parent="COM-100"),
        _story(
            "COM-2",
            "Implement secure login flow",
            state=state,
            parent="COM-100",
        ),
    ]
    with patch(
        "backlog_cleanup.delete_issue",
        new=AsyncMock(return_value={"identifier": "COM-2", "deleted": True}),
    ) as delete, patch(
        "backlog_cleanup.update_priority",
        new=AsyncMock(return_value={}),
    ):
        result = asyncio.run(plan_cleanup(backlog, "", dry_run=False))

    assert result["deletions_applied"] == 0
    assert result["duplicates"] == []
    delete.assert_not_awaited()


def test_story_without_parent_never_issues_delete():
    backlog = [
        _story("COM-1", "Build secure login flow", parent="COM-100"),
        _story(
            "COM-2",
            "Implement secure login flow",
            parent=None,
        ),
    ]
    with patch(
        "backlog_cleanup.delete_issue",
        new=AsyncMock(return_value={"identifier": "COM-2", "deleted": True}),
    ) as delete, patch(
        "backlog_cleanup.update_priority",
        new=AsyncMock(return_value={}),
    ):
        result = asyncio.run(plan_cleanup(backlog, "", dry_run=False))

    assert result["deletions_applied"] == 0
    delete.assert_not_awaited()


def test_story_with_children_never_issues_delete():
    backlog = [
        _story("COM-1", "Build secure login flow", parent="COM-100"),
        _story(
            "COM-2",
            "Implement secure login flow",
            parent="COM-100",
        ),
        _story("COM-3", "Child story", parent="COM-2"),
    ]
    with patch(
        "backlog_cleanup.delete_issue",
        new=AsyncMock(return_value={"identifier": "COM-2", "deleted": True}),
    ) as delete, patch(
        "backlog_cleanup.update_priority",
        new=AsyncMock(return_value={}),
    ):
        result = asyncio.run(plan_cleanup(backlog, "", dry_run=False))

    assert result["deletions_applied"] == 0
    assert result["duplicates"] == []
    delete.assert_not_awaited()


@pytest.mark.parametrize("state", ["Backlog", "Todo", "Ready"])
def test_deletable_leaf_state_deletes_duplicate(state):
    backlog = [
        _story("COM-1", "Build secure login flow", parent="COM-100"),
        _story(
            "COM-2",
            "Implement secure login flow",
            state=state,
            parent="COM-100",
        ),
    ]
    with patch(
        "backlog_cleanup.delete_issue",
        new=AsyncMock(return_value={"identifier": "COM-2", "deleted": True}),
    ) as delete, patch(
        "backlog_cleanup.update_priority",
        new=AsyncMock(return_value={}),
    ):
        result = asyncio.run(plan_cleanup(backlog, "", dry_run=False))

    assert result["deletions_applied"] == 1
    assert result["duplicates"][0]["keep"] == "COM-1"
    assert result["duplicates"][0]["drop"] == ["COM-2"]
    delete.assert_awaited_once_with("COM-2")
