"""Tests for pure story readiness checklist checks."""

from readiness import readiness_checklist


def _item(result: dict, key: str) -> dict:
    return next(item for item in result["items"] if item["key"] == key)


def test_fully_ready_story_passes_all_checks():
    result = readiness_checklist(
        {
            "identifier": "COM-100",
            "description": "## Acceptance Criteria\nCriteria\n## Test Plan\nTests",
            "priority": 2,
            "parent": "COM-1",
        }
    )
    assert result["ready"] is True
    assert [item["key"] for item in result["items"]] == [
        "acceptance_criteria",
        "testable",
        "dependencies",
        "sized",
        "breakdown",
        "no_blockers",
    ]
    assert all(item["passed"] for item in result["items"])


def test_story_missing_everything_passes_only_no_blockers():
    result = readiness_checklist(
        {"identifier": "COM-100", "description": "", "priority": None, "parent": None}
    )
    assert result["ready"] is False
    for key in ("acceptance_criteria", "testable", "dependencies", "sized", "breakdown"):
        assert _item(result, key)["passed"] is False
    assert _item(result, "no_blockers")["passed"] is True


def test_acceptance_criteria_can_come_from_specs():
    result = readiness_checklist(
        {"identifier": "COM-100"}, specs={"acceptance_criteria": "AC"}
    )
    assert _item(result, "acceptance_criteria")["passed"] is True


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


def test_breakdown_passes_for_story_with_a_child():
    result = readiness_checklist(
        {"identifier": "COM-100", "parent": None},
        children=[{"identifier": "COM-101", "parent": "COM-100"}],
    )
    assert _item(result, "breakdown")["passed"] is True


def test_breakdown_fails_for_orphan_without_children():
    result = readiness_checklist({"identifier": "COM-100", "parent": None}, children=[])
    assert _item(result, "breakdown")["passed"] is False


def test_no_blockers_fails_when_a_blocker_is_not_terminal():
    result = readiness_checklist(
        {"identifier": "COM-100"},
        specs={"blocked_by": ["COM-101", "COM-102"]},
        blocker_states={"COM-101": "Done", "COM-102": "In Progress"},
    )
    assert _item(result, "no_blockers")["passed"] is False


def test_no_blockers_passes_when_all_blockers_are_terminal():
    result = readiness_checklist(
        {"identifier": "COM-100"},
        specs={"blocked_by": ["COM-101", "COM-102", "COM-103", "COM-104"]},
        blocker_states={
            "COM-101": "Done",
            "COM-102": "Canceled",
            "COM-103": "Duplicate",
            "COM-104": "Archived",
        },
    )
    assert _item(result, "no_blockers")["passed"] is True


def test_empty_test_plan_section_does_not_count_as_testable():
    result = readiness_checklist(
        {"identifier": "COM-100", "description": "## 3. Test Plan\n"}
    )
    assert _item(result, "testable")["passed"] is False


def test_nonblank_test_plan_section_counts_as_testable():
    result = readiness_checklist(
        {"identifier": "COM-100", "description": "## 3. Test Plan\nRun the tests"}
    )
    assert _item(result, "testable")["passed"] is True
