"""Pure story readiness checklist checks."""

from __future__ import annotations


def readiness_checklist(story: dict) -> dict:
    """Return four fail-soft readiness checks for a story."""
    description = (story.get("description") or "").lower()
    parent = story.get("parent")
    priority = story.get("priority")

    checks = [
        (
            "clear_ac",
            "Clear acceptance criteria",
            "acceptance criteria" in description,
            "Acceptance criteria are described."
            if "acceptance criteria" in description
            else "Acceptance criteria are missing.",
        ),
        (
            "dependencies",
            "Dependencies identified",
            "dependenc" in description or bool(parent),
            "Dependencies are identified."
            if "dependenc" in description or bool(parent)
            else "Dependencies are not identified.",
        ),
        (
            "testable",
            "Testable",
            "test plan" in description or "testable" in description,
            "A test plan or testability note is present."
            if "test plan" in description or "testable" in description
            else "No test plan or testability note is present.",
        ),
        (
            "sized",
            "Sized",
            isinstance(priority, int) and priority > 0,
            "A positive priority is assigned."
            if isinstance(priority, int) and priority > 0
            else "A positive priority is not assigned.",
        ),
    ]
    items = [
        {"key": key, "label": label, "passed": passed, "reason": reason}
        for key, label, passed, reason in checks
    ]
    return {
        "identifier": story.get("identifier"),
        "ready": all(item["passed"] for item in items),
        "items": items,
    }
