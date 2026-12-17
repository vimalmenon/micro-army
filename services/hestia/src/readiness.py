"""Pure story readiness checklist checks (Definition of Ready)."""

from __future__ import annotations

import re

_TERMINAL_STATES = {"Done", "Canceled", "Duplicate", "Archived"}
_ACCEPTANCE_CRITERIA_SECTION = re.compile(
    r"^[ \t]*##(?:[ \t]+\d+\.)?[ \t]+acceptance[ \t]+criteria[ \t]*\r?\n"
    r"(.*?)(?=^[ \t]*#{1,2}[ \t]|\Z)",
    re.IGNORECASE | re.MULTILINE | re.DOTALL,
)


_TEST_PLAN_SECTION = re.compile(
    r"^[ \t]*##(?:[ \t]+\d+\.)?[ \t]+test[ \t]+plan[ \t]*\r?\n"
    r"(.*?)(?=^[ \t]*#{1,2}[ \t]|\Z)",
    re.IGNORECASE | re.MULTILINE | re.DOTALL,
)


def _has_test_plan(description: str) -> bool:
    return any(section[1].strip() for section in _TEST_PLAN_SECTION.finditer(description))


def readiness_checklist(story, specs=None, children=None, blocker_states=None):
    """Return the six Definition-of-Ready checks for a story.

    Optional ``specs`` (structured specs: ``acceptance_criteria``/``test_notes``/
    ``blocked_by``), ``children`` (the story's sub-stories) and ``blocker_states``
    (identifier -> state) enrich the checks; when omitted the corresponding
    checks fall back to the story's description/parent/priority alone.
    """
    specs = specs or {}
    blocker_states = blocker_states or {}
    identifier = story.get("identifier")
    description = story.get("description") or ""
    text = description.lower()
    parent = story.get("parent")
    priority = story.get("priority")
    blockers = specs.get("blocked_by") or []
    if isinstance(blockers, str):
        blockers = blockers.split(",")
    blockers = [str(blocker).strip() for blocker in blockers if str(blocker).strip()]

    has_acceptance_criteria = bool((specs.get("acceptance_criteria") or "").strip()) or any(
        section[1].strip()
        for section in _ACCEPTANCE_CRITERIA_SECTION.finditer(description)
    )
    testable = (
        bool((specs.get("test_notes") or "").strip())
        or _has_test_plan(description)
        or "testable" in text
    )
    has_breakdown = bool(parent) or (
        bool(identifier)
        and any(
            child.get("parent") == identifier and child.get("identifier") != identifier
            for child in children or []
        )
    )

    checks = [
        (
            "acceptance_criteria",
            "Acceptance criteria",
            has_acceptance_criteria,
            "Acceptance criteria are described.",
            "Acceptance criteria are missing.",
        ),
        (
            "testable",
            "Testable",
            testable,
            "A test plan or testability note is present.",
            "No test plan or testability note is present.",
        ),
        (
            "dependencies",
            "Dependencies identified",
            "dependenc" in text or bool(parent),
            "Dependencies are identified.",
            "Dependencies are not identified.",
        ),
        (
            "sized",
            "Sized",
            type(priority) is int and priority > 0,
            "A positive priority is assigned.",
            "A positive priority is not assigned.",
        ),
        (
            "breakdown",
            "Story breakdown",
            has_breakdown,
            "The story has children or is a sub-story.",
            "The story has no children and is not a sub-story.",
        ),
        (
            "no_blockers",
            "No open blockers",
            all(blocker_states.get(blocker) in _TERMINAL_STATES for blocker in blockers),
            "No open blockers are listed.",
            "One or more listed blockers are not in a terminal state.",
        ),
    ]
    items = [
        {
            "key": key,
            "label": label,
            "passed": passed,
            "reason": success if passed else failure,
        }
        for key, label, passed, success, failure in checks
    ]
    return {
        "identifier": identifier,
        "ready": all(item["passed"] for item in items),
        "items": items,
    }
