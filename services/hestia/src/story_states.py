"""Canonical story-state vocabulary (COM-957).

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

STORY_STATES: tuple[str, ...] = (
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
)

TERMINAL_STATES: frozenset[str] = frozenset(
    {"Done", "Canceled", "Duplicate", "Archived"}
)
ACTIVE_STATES: frozenset[str] = frozenset(STORY_STATES) - TERMINAL_STATES
IN_FLIGHT_STATES: frozenset[str] = frozenset({"In Progress", "In Review", "Todo"})
DELETABLE_STATES: frozenset[str] = frozenset({"Backlog", "Todo", "Ready"})
INTAKE_STATES = ACTIVE_STATES
# Open, actionable leaf stories eligible for allocation counting — excludes the
# pre-start Pending/Ready stages and stories awaiting QA.
OPEN_STATES: frozenset[str] = frozenset({"Todo", "Backlog", "In Progress", "Blocked"})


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
