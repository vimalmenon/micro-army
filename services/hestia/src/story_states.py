"""Canonical story-state vocabulary (COM-957, COM-1121).

Single source of truth for the workflow statuses a story can be in.
The eight non-terminal states plus the four terminal states together form the
documented status standard; every derived filter/set is defined here once and
imported by the modules that consume it, so a new state added here propagates
to every consumer instead of being silently dropped by one filter.

Shared contract with the admin frontend: vimalmenon/web apps/admin/src/lib/po.ts
defines STORY_STATE / STORY_STATES / StoryState (single source of truth for the
UI). This module is the backend mirror for the same canonical vocabulary and
derives all backend sets from it. When adding or renaming a story state, update
both po.ts and this module together. Keep the API/DB state string values
identical, e.g. 'In Progress', 'In Review'.
"""

from collections.abc import Mapping

BACKLOG_STATE = "Backlog"
TODO_STATE = "Todo"
PENDING_STATE = "Pending"
GROOMING_STATE = "Grooming"
READY_STATE = "Ready"
IN_PROGRESS_STATE = "In Progress"
IN_REVIEW_STATE = "In Review"
BLOCKED_STATE = "Blocked"
DONE_STATE = "Done"
CANCELED_STATE = "Canceled"
DUPLICATE_STATE = "Duplicate"
ARCHIVED_STATE = "Archived"

STATE_CONSTANTS: tuple[str, ...] = (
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
)

STORY_STATES: tuple[str, ...] = STATE_CONSTANTS

TERMINAL_STATES: frozenset[str] = frozenset(
    {DONE_STATE, CANCELED_STATE, DUPLICATE_STATE, ARCHIVED_STATE}
)
ACTIVE_STATES: frozenset[str] = frozenset(STORY_STATES) - TERMINAL_STATES
IN_FLIGHT_STATES: frozenset[str] = frozenset(
    {IN_PROGRESS_STATE, IN_REVIEW_STATE, TODO_STATE}
)
DELETABLE_STATES: frozenset[str] = frozenset({BACKLOG_STATE, TODO_STATE, READY_STATE})
GROOMABLE_STATES: frozenset[str] = frozenset({TODO_STATE, GROOMING_STATE})
INTAKE_STATES = ACTIVE_STATES
# Open, actionable leaf stories eligible for allocation counting — excludes the
# pre-start Pending/Ready stages and stories awaiting QA.
OPEN_STATES: frozenset[str] = frozenset(
    {TODO_STATE, BACKLOG_STATE, IN_PROGRESS_STATE, BLOCKED_STATE}
)


def normalize_state(state: object) -> str:
    """Return a state string normalized to its canonical sentence-case form.

    Maps legacy lowercase / whitespace / alternate-case variants (e.g. "done",
    " in progress ") back to the canonical vocabulary so comparisons are
    case-insensitive but return the standard label. Unrecognized values are
    returned stripped and unchanged.
    """
    text = str(state or "").strip()
    for canonical in STORY_STATES:
        if text.lower() == canonical.lower():
            return canonical
    return text


def _state_text(value: object) -> str:
    if isinstance(value, Mapping):
        return str(value.get("state") or "")
    return str(value or "")


def is_deletable(state: object) -> bool:
    """Return True when the state is a deletable leaf state."""
    return _state_text(state) in DELETABLE_STATES


def is_in_flight(state: object) -> bool:
    """Return True when the state is considered in-flight work."""
    return _state_text(state) in IN_FLIGHT_STATES


def is_groomable(state: object) -> bool:
    """Return True when the state is eligible for the grooming pass."""
    return _state_text(state) in GROOMABLE_STATES
