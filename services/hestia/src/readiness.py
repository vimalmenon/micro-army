"""Pure story readiness checklist checks (Definition of Ready)."""

from __future__ import annotations

import re
from collections.abc import Mapping

from story_structure import (
    StoryStructure,
    has_real_acceptance_criteria,
    structure_children,
    validate_story_structure,
)

_TERMINAL_STATES = {"Done", "Canceled", "Duplicate", "Archived"}
_STRUCTURE_LABELS = {
    "missing_acceptance_criteria": "Missing acceptance criteria",
    "placeholder_acceptance_criteria": "Placeholder-only acceptance criteria",
    "blocked_placeholder_acceptance_criteria": "Blocked with placeholder-only acceptance criteria",
    "unparented_story": "Unparented story",
    "invalid_parent": "Invalid parent",
    "invalid_child_linkage": "Invalid child linkage",
    "invalid_state": "Invalid state",
}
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
    return any(
        section[1].strip() for section in _TEST_PLAN_SECTION.finditer(description)
    )


def story_acceptance_criteria(
    story: Mapping, specs: Mapping | None = None
) -> str | list[str] | tuple[str, ...] | None:
    for criteria in (
        (specs or {}).get("acceptance_criteria"),
        story.get("acceptance_criteria"),
        (story.get("specs") or {}).get("acceptance_criteria"),
    ):
        if isinstance(criteria, str) and criteria.strip():
            return criteria
        if isinstance(criteria, (list, tuple)) and any(
            isinstance(criterion, str) and criterion.strip() for criterion in criteria
        ):
            return criteria
    return next(
        (
            section[1].strip()
            for section in _ACCEPTANCE_CRITERIA_SECTION.finditer(
                story.get("description") or ""
            )
            if section[1].strip()
        ),
        None,
    )


def readiness_checklist(story, specs=None, children=None, blocker_states=None):
    """Return the six Definition-of-Ready checks and blocking structure violations.

    Optional ``specs`` (structured specs: ``acceptance_criteria``/``test_notes``/
    ``blocked_by``), ``children`` (the story's sub-stories) and ``blocker_states``
    (identifier -> state) enrich the checks; when omitted the corresponding
    checks use the story's own fields.
    """
    if isinstance(story, StoryStructure):
        story = story.model_dump(exclude_unset=True)
    structure_story = StoryStructure.model_validate(story)
    children = structure_children(structure_story, children)
    specs = specs or {}
    blocker_states = blocker_states or {}
    identifier = story.get("identifier")
    description = story.get("description") or ""
    text = description.lower()
    parent = structure_story.parent
    story_id = structure_story.identifier.strip()
    priority = story.get("priority")
    blockers = specs.get("blocked_by") or []
    if isinstance(blockers, str):
        blockers = blockers.split(",")
    blockers = [str(blocker).strip() for blocker in blockers if str(blocker).strip()]

    acceptance_criteria = story_acceptance_criteria(story, specs)
    testable = (
        bool((specs.get("test_notes") or "").strip())
        or _has_test_plan(description)
        or "testable" in text
    )
    has_breakdown = bool(parent and parent != story_id) or (
        bool(story_id)
        and any(
            child.identifier.strip() not in ("", story_id)
            and child.parent in (None, story_id)
            for child in children
        )
    )

    checks = [
        (
            "acceptance_criteria",
            "Acceptance criteria",
            has_real_acceptance_criteria(acceptance_criteria),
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
            all(
                blocker_states.get(blocker) in _TERMINAL_STATES for blocker in blockers
            ),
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
    structure = validate_story_structure(
        structure_story, sub_stories=children, acceptance_criteria=acceptance_criteria
    )
    items.extend(
        {
            "key": violation.code,
            "label": f"Story structure: {_STRUCTURE_LABELS[violation.code]}",
            "passed": False,
            "reason": violation.message,
            "blocking": True,
        }
        for violation in structure.blocking_violations
    )
    return {
        "identifier": identifier,
        "ready": all(item["passed"] for item in items),
        "items": items,
    }


def _has_placeholder_ac(story: Mapping) -> bool:
    """Return True when the story has only placeholder acceptance criteria."""
    ac = story_acceptance_criteria(story)
    if not ac:
        return True
    if isinstance(ac, str):
        text = ac.strip().lower()
        # Check if the text is empty or contains only placeholder keywords
        if not text:
            return True
        # Remove common prefixes like "- " or "• "
        cleaned = re.sub(r'^[\-\•\*]\s*', '', text).strip()
        return cleaned in ("", "todo", "tbd", "n/a", "none", "placeholder")
    if isinstance(ac, (list, tuple)):
        return all(
            not isinstance(c, str) or _has_placeholder_ac({"description": c})
            for c in ac
        )
    return True


def epic_qa_checklist(
    epic: Mapping,
    children: list[Mapping],
    specs: Mapping | None = None,
) -> dict:
    """Return the epic-level QA validation checklist.

    An epic is QA-ready when:
    - All child stories are Done with individually verified acceptance criteria
    - Epic-level acceptance criteria are collectively satisfied
    - No cross-story regressions or gaps
    - Epic rollup closure to Done is possible

    Optional ``specs`` (structured specs: ``acceptance_criteria``) enriches the
    epic-level AC check; when omitted the epic's own fields are used.
    """
    if isinstance(epic, StoryStructure):
        epic = epic.model_dump(exclude_unset=True)
    identifier = epic.get("identifier")
    specs = specs or {}
    epic_ac = story_acceptance_criteria(epic, specs)
    has_epic_ac = has_real_acceptance_criteria(epic_ac)

    # Check 1: all children are Done
    done_children = [
        child
        for child in children
        if (child.get("state") or "").strip() in _TERMINAL_STATES
    ]
    all_children_done = len(children) > 0 and len(done_children) == len(children)

    # Check 2: all children have individually verified acceptance criteria
    children_with_ac = [
        child
        for child in done_children
        if has_real_acceptance_criteria(story_acceptance_criteria(child))
    ]
    all_children_have_ac = len(children_with_ac) == len(done_children)

    # Check 3: no cross-story regressions or gaps (placeholder AC in any child)
    children_with_placeholder = [
        child
        for child in done_children
        if _has_placeholder_ac(child)
    ]
    no_regressions = len(children_with_placeholder) == 0

    # Check 4: epic rollup closure to Done is possible (epic has AC and all children done)
    rollup_possible = has_epic_ac and all_children_done and all_children_have_ac

    checks = [
        (
            "all_children_done",
            "All child stories Done",
            all_children_done,
            f"All {len(children)} child stories are in terminal states.",
            f"{len(children) - len(done_children)} child stories are not Done.",
        ),
        (
            "children_have_ac",
            "Children have acceptance criteria",
            all_children_have_ac,
            "All Done children have real acceptance criteria.",
            f"{len(done_children) - len(children_with_ac)} Done children lack acceptance criteria.",
        ),
        (
            "no_regressions",
            "No cross-story regressions",
            no_regressions,
            "No Done children have placeholder-only acceptance criteria.",
            f"{len(children_with_placeholder)} Done children have placeholder-only AC.",
        ),
        (
            "epic_ac",
            "Epic-level acceptance criteria",
            has_epic_ac,
            "Epic has real acceptance criteria.",
            "Epic lacks acceptance criteria.",
        ),
        (
            "rollup_possible",
            "Epic rollup closure possible",
            rollup_possible,
            "Epic can be rolled up to Done.",
            "Epic cannot be rolled up to Done yet.",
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
        "total_children": len(children),
        "done_children": len(done_children),
    }
