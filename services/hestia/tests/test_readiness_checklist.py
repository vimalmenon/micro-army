"""Tests for pure story readiness checklist checks."""

from readiness import readiness_checklist


def _item(result: dict, key: str) -> dict:
    return next(item for item in result["items"] if item["key"] == key)


def test_fully_ready_story_passes_all_checks():
    result = readiness_checklist(
        {
            "identifier": "COM-100",
            "description": (
                "Acceptance criteria, dependencies, and test plan are documented."
            ),
            "priority": 2,
            "parent": "COM-1",
        }
    )
    assert result["ready"] is True
    assert all(item["passed"] for item in result["items"])


def test_story_missing_everything_fails_all_checks():
    result = readiness_checklist(
        {"identifier": "COM-100", "description": "", "priority": None, "parent": None}
    )
    assert result["ready"] is False
    assert all(not item["passed"] for item in result["items"])


def test_latest_does_not_count_as_testable():
    result = readiness_checklist({"description": "latest release notes"})
    assert _item(result, "testable")["passed"] is False


def test_parent_identifies_dependencies():
    result = readiness_checklist({"description": "", "parent": "COM-1"})
    assert _item(result, "dependencies")["passed"] is True


def test_zero_and_missing_priority_are_not_sized():
    assert _item(
        readiness_checklist({"description": "", "priority": 0}), "sized"
    )["passed"] is False
    assert _item(
        readiness_checklist({"description": "", "priority": None}), "sized"
    )["passed"] is False
