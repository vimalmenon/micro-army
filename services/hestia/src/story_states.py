"""Canonical story-state vocabulary (COM-957).

Single source of truth for the workflow statuses a Linear story can be in.
The six non-terminal states plus the four terminal states together form the
documented status standard; every derived filter/set is defined here once and
imported by the modules that consume it, so a new state added here propagates
to every consumer instead of being silently dropped by one filter.
"""

STORY_STATES: tuple[str, ...] = (
    "Backlog",
    "Todo",
    "Pending",
    "Grooming",
    "Ready",
    "In Progress",
    "Blocked",
    "Done",
    "Canceled",
    "Duplicate",
    "Archived",
)

TERMINAL_STATES: frozenset[str] = frozenset(
    {"Done", "Canceled", "Duplicate", "Archived"}
)
ACTIVE_STATES: frozenset[str] = frozenset(
    {"Backlog", "Todo", "Pending", "Grooming", "Ready", "In Progress", "Blocked"}
)
IN_FLIGHT_STATES: frozenset[str] = frozenset({"In Progress", "Todo"})
DELETABLE_STATES: frozenset[str] = frozenset({"Backlog", "Todo", "Ready"})
INTAKE_STATES: frozenset[str] = frozenset(
    {"Backlog", "Todo", "Pending", "Grooming", "Ready", "In Progress", "Blocked"}
)
# Open, actionable leaf stories eligible for allocation counting — excludes the
# pre-start Pending/Ready stages.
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
