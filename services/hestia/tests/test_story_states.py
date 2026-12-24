"""Tests for the canonical story-state vocabulary (COM-957)."""

import pathlib
import re

import pytest
from story_states import (
    ACTIVE_STATES,
    ARCHIVED_STATE,
    BACKLOG_STATE,
    BLOCKED_STATE,
    CANCELED_STATE,
    DELETABLE_STATES,
    DONE_STATE,
    DUPLICATE_STATE,
    GROOMABLE_STATES,
    GROOMING_STATE,
    IN_FLIGHT_STATES,
    IN_PROGRESS_STATE,
    INTAKE_STATES,
    IN_REVIEW_STATE,
    OPEN_STATES,
    PENDING_STATE,
    READY_STATE,
    STATE_CONSTANTS,
    STORY_STATES,
    TERMINAL_STATES,
    TODO_STATE,
    is_deletable,
    is_groomable,
    is_in_flight,
    normalize_state,
)

CANONICAL = {
    "Backlog",
    "Todo",
    "Pending",
    "Grooming",
    "Ready",
    "In Progress",
    "In Review",
    "Blocked",
    "Done",
    "Canceled",
    "Duplicate",
    "Archived",
}


def test_story_states_are_the_twelve_canonical_states():
    assert len(STORY_STATES) == 12
    assert STORY_STATES[5:8] == ("In Progress", "In Review", "Blocked")
    assert len(STORY_STATES) == len(set(STORY_STATES))  # no duplicates
    assert set(STORY_STATES) == CANONICAL


def test_derived_sets_have_expected_members():
    assert TERMINAL_STATES == {"Done", "Canceled", "Duplicate", "Archived"}
    assert ACTIVE_STATES == {
        "Backlog",
        "Todo",
        "Pending",
        "Grooming",
        "Ready",
        "In Progress",
        "In Review",
        "Blocked",
    }
    assert IN_FLIGHT_STATES == {"In Progress", "In Review", "Todo"}
    assert DELETABLE_STATES == {"Backlog", "Todo", "Ready"}
    assert INTAKE_STATES == ACTIVE_STATES
    assert OPEN_STATES == {"Todo", "Backlog", "In Progress", "Blocked"}


def test_active_and_terminal_partition_the_vocabulary():
    assert ACTIVE_STATES.isdisjoint(TERMINAL_STATES)
    assert ACTIVE_STATES | TERMINAL_STATES == CANONICAL
    assert set(STORY_STATES) == CANONICAL


def test_normalize_state_maps_legacy_variants():
    assert normalize_state("done") == "Done"
    assert normalize_state("Done") == "Done"
    assert normalize_state("  in progress  ") == "In Progress"
    assert normalize_state("IN PROGRESS") == "In Progress"
    assert normalize_state(" in review ") == "In Review"
    assert normalize_state("backlog") == "Backlog"
    assert normalize_state(None) == ""
    assert normalize_state("Bogus") == "Bogus"


def test_normalize_state_is_identity_on_canonical():
    for state in STORY_STATES:
        assert normalize_state(state) == state


def test_canonical_state_constants_match_vocabulary():
    assert (
        BACKLOG_STATE,
        TODO_STATE,
        PENDING_STATE,
        GROOMING_STATE,
        READY_STATE,
        IN_PROGRESS_STATE,
        IN_REVIEW_STATE,
        BLOCKED_STATE,
        DONE_STATE,
        CANCELED_STATE,
        DUPLICATE_STATE,
        ARCHIVED_STATE,
    ) == STORY_STATES
    assert STATE_CONSTANTS == STORY_STATES
    assert GROOMABLE_STATES == frozenset({TODO_STATE, GROOMING_STATE})


def test_derived_sets_are_immutable_frozensets():
    for value in (
        TERMINAL_STATES,
        ACTIVE_STATES,
        IN_FLIGHT_STATES,
        DELETABLE_STATES,
        GROOMABLE_STATES,
        OPEN_STATES,
        INTAKE_STATES,
    ):
        assert isinstance(value, frozenset)
    assert GROOMABLE_STATES == {TODO_STATE, GROOMING_STATE}


@pytest.mark.parametrize(
    "state, deletable, in_flight, groomable",
    [
        (BACKLOG_STATE, True, False, False),
        (TODO_STATE, True, True, True),
        (PENDING_STATE, False, False, False),
        (GROOMING_STATE, False, False, True),
        (READY_STATE, True, False, False),
        (IN_PROGRESS_STATE, False, True, False),
        (IN_REVIEW_STATE, False, True, False),
        (BLOCKED_STATE, False, False, False),
        (DONE_STATE, False, False, False),
        (CANCELED_STATE, False, False, False),
        (DUPLICATE_STATE, False, False, False),
        (ARCHIVED_STATE, False, False, False),
        ("bogus", False, False, False),
        ("", False, False, False),
        (None, False, False, False),
    ],
)
def test_state_predicate_truth_tables(state, deletable, in_flight, groomable):
    assert is_deletable(state) is deletable
    assert is_in_flight(state) is in_flight
    assert is_groomable(state) is groomable
    assert is_deletable({"state": state}) is deletable
    assert is_in_flight({"state": state}) is in_flight
    assert is_groomable({"state": state}) is groomable


def _parse_frontend_story_states(ts_path: pathlib.Path) -> set[str]:
    text = ts_path.read_text(encoding="utf-8")
    match = re.search(r"STORY_STATES\s*=\s*\[(.*?)\]\s*as\s*const", text, re.DOTALL)
    if match is None:
        raise AssertionError("STORY_STATES array not found in po.ts")
    return set(re.findall(r"['\"]([^'\"]+)['\"]", match.group(1)))


def test_frontend_vocabulary_matches_backend():
    # Locate the admin frontend's po.ts next to the micro-army checkout; skip
    # (rather than fail) when the web repo is not checked out (e.g. micro-army CI).
    repo_root = pathlib.Path(__file__).resolve().parents[3]
    ts_path = repo_root.parent / "web" / "apps" / "admin" / "src" / "lib" / "po.ts"
    if not ts_path.exists():
        pytest.skip("web repo not checked out alongside micro-army")
    assert _parse_frontend_story_states(ts_path) == set(STORY_STATES)
