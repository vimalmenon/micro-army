"""Consumer guard tests for the canonical story-state module (COM-1121)."""

import ast
import asyncio
import pathlib
import re
from unittest.mock import AsyncMock, patch

import pytest
import story_states

SRC = pathlib.Path(__file__).resolve().parents[1] / "src"
CONSUMERS = ("grooming.py", "po.py", "daily_digest.py", "backlog_cleanup.py")
STATE_LITERAL_PATTERN = re.compile(
    r"['\"](?:"
    + "|".join(re.escape(state) for state in story_states.STORY_STATES)
    + r")['\"]"
)


@pytest.mark.parametrize("module_name", CONSUMERS)
def test_consumer_has_no_literal_state_strings(module_name):
    source = (SRC / module_name).read_text(encoding="utf-8")
    assert STATE_LITERAL_PATTERN.search(source) is None
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            assert node.value not in story_states.STORY_STATES


@pytest.mark.parametrize("module_name", CONSUMERS)
def test_consumer_imports_story_states(module_name):
    tree = ast.parse((SRC / module_name).read_text(encoding="utf-8"))
    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module == "story_states"
        for alias in node.names
    }
    assert imported


def test_grooming_uses_shared_state_constants():
    import grooming

    assert grooming.TODO_STATE is story_states.TODO_STATE
    assert grooming.GROOMING_STATE is story_states.GROOMING_STATE
    assert grooming.BLOCKED_STATE is story_states.BLOCKED_STATE
    assert grooming.ARCHIVED_STATE is story_states.ARCHIVED_STATE
    assert grooming.STORY_STATES is story_states.STORY_STATES
    assert story_states.is_groomable(grooming.TODO_STATE)
    assert story_states.is_groomable(grooming.GROOMING_STATE)


def test_po_uses_shared_state_constants_and_sets():
    import po

    assert po.CODING_PICKUP_STATES == frozenset({story_states.READY_STATE})
    assert po.REVIEW_STATE == story_states.IN_REVIEW_STATE
    assert po.LEGACY_STATE_MAP == {
        story_states.BACKLOG_STATE: story_states.BACKLOG_STATE,
        story_states.TODO_STATE: story_states.TODO_STATE,
        story_states.IN_PROGRESS_STATE: story_states.IN_PROGRESS_STATE,
        story_states.DONE_STATE: story_states.DONE_STATE,
        story_states.CANCELED_STATE: story_states.CANCELED_STATE,
        story_states.ARCHIVED_STATE: story_states.ARCHIVED_STATE,
    }
    picked = po.build_state_attribution_fields(
        story_states.IN_PROGRESS_STATE, "homelab"
    )
    assert picked.get("picked_by_agent") == "homelab"
    finished = po.build_state_attribution_fields(story_states.DONE_STATE, "homelab")
    assert finished.get("finished_by_agent") == "homelab"
    assert po.build_state_attribution_fields(story_states.TODO_STATE, "homelab") == {}


def test_daily_digest_backlog_filter_uses_todo_constant():
    import daily_digest

    backlog = [
        {"identifier": "COM-1", "title": "A todo", "state": story_states.TODO_STATE},
        {"identifier": "COM-2", "title": "A ready", "state": story_states.READY_STATE},
        {"identifier": "COM-3", "title": "A done", "state": story_states.DONE_STATE},
    ]
    with patch.object(
        daily_digest, "get_backlog", AsyncMock(return_value=backlog)
    ) as mock_backlog:
        collected = asyncio.run(daily_digest._collect(["backlog"]))
    mock_backlog.assert_awaited_once()
    assert collected["backlog"] == "COM-1 A todo"


@pytest.mark.parametrize(
    "state, expected",
    [
        (story_states.BACKLOG_STATE, True),
        (story_states.TODO_STATE, True),
        (story_states.READY_STATE, True),
        (story_states.PENDING_STATE, False),
        (story_states.GROOMING_STATE, False),
        (story_states.IN_PROGRESS_STATE, False),
        (story_states.IN_REVIEW_STATE, False),
        (story_states.BLOCKED_STATE, False),
        (story_states.DONE_STATE, False),
        (story_states.CANCELED_STATE, False),
        (story_states.DUPLICATE_STATE, False),
        (story_states.ARCHIVED_STATE, False),
        ("unknown", False),
    ],
)
def test_backlog_cleanup_leaf_rule_uses_shared_predicate(state, expected):
    import backlog_cleanup

    story = {"identifier": "COM-1", "parent": "COM-0", "state": state}
    assert backlog_cleanup.is_deletable(story, set()) is expected
    assert story_states.is_deletable(state) is expected
    assert backlog_cleanup.is_deletable(story) is expected
    assert backlog_cleanup.is_deletable({**story, "parent": None}, set()) is False
    assert backlog_cleanup.is_deletable(story, {"COM-1"}) is False


def test_story_states_module_is_dependency_free():
    tree = ast.parse((SRC / "story_states.py").read_text(encoding="utf-8"))
    imports = [
        node.module
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module
    ]
    imports += [
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    ]
    assert all(mod == "collections.abc" for mod in imports)
