"""Tests for pure story readiness checklist checks."""

import pytest
from readiness import readiness_checklist
from story_structure import PLACEHOLDER_ACCEPTANCE_CRITERIA, StoryStructure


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
    for key in (
        "acceptance_criteria",
        "testable",
        "dependencies",
        "sized",
        "breakdown",
    ):
        assert _item(result, key)["passed"] is False
    assert _item(result, "no_blockers")["passed"] is True


def test_acceptance_criteria_can_come_from_specs():
    result = readiness_checklist(
        {"identifier": "COM-100"}, specs={"acceptance_criteria": "AC"}
    )
    assert _item(result, "acceptance_criteria")["passed"] is True


def test_placeholder_only_acceptance_criteria_do_not_count_for_readiness():
    result = readiness_checklist(
        {"identifier": "COM-100", "state": "Blocked", "children": ["COM-101"]},
        specs={"acceptance_criteria": PLACEHOLDER_ACCEPTANCE_CRITERIA},
    )
    assert not _item(result, "acceptance_criteria")["passed"]
    assert _item(result, "placeholder_acceptance_criteria")["blocking"]
    assert _item(result, "blocked_placeholder_acceptance_criteria")["blocking"]


def test_latest_does_not_count_as_testable():
    result = readiness_checklist({"description": "latest release notes"})
    assert _item(result, "testable")["passed"] is False


def test_parent_identifies_dependencies():
    result = readiness_checklist({"description": "", "parent": "COM-1"})
    assert _item(result, "dependencies")["passed"] is True


def test_zero_and_missing_priority_are_not_sized():
    assert (
        _item(readiness_checklist({"description": "", "priority": 0}), "sized")[
            "passed"
        ]
        is False
    )
    assert (
        _item(readiness_checklist({"description": "", "priority": None}), "sized")[
            "passed"
        ]
        is False
    )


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


@pytest.mark.parametrize("criteria", [None, "", ["", " "]])
def test_main_story_requires_nonempty_acceptance_criteria(criteria):
    result = readiness_checklist(
        {
            "identifier": "COM-100",
            "description": "## Acceptance Criteria\n \n## Test Plan\nRun the test",
            "acceptance_criteria": criteria,
        },
        children=[{"identifier": "COM-101", "parent": "COM-100"}],
    )
    item = _item(result, "missing_acceptance_criteria")
    assert item["passed"] is False
    assert item["blocking"] is True
    assert "acceptance criteria" in item["label"].lower()
    assert result["ready"] is False


@pytest.mark.parametrize(
    ("fields", "specs"),
    [
        (
            {
                "description": "## Acceptance Criteria\nSearch works\n## Test Plan\nRun it"
            },
            None,
        ),
        ({}, {"acceptance_criteria": "Search works"}),
        ({"acceptance_criteria": ["Search works"]}, None),
        ({"specs": {"acceptance_criteria": "Search works"}}, None),
    ],
)
def test_main_story_accepts_structured_or_legacy_criteria(fields, specs):
    story = {"identifier": "COM-100", "children": ["COM-101"], **fields}
    result = readiness_checklist(story, specs=specs)
    assert _item(result, "acceptance_criteria")["passed"] is True
    assert len(result["items"]) == 6

    without_children = readiness_checklist(story, specs=specs, children=[])
    item = _item(without_children, "unparented_story")
    assert item["passed"] is False
    assert item["blocking"] is True
    assert "no parent and no sub-stories" in item["reason"]
    assert without_children["ready"] is False


@pytest.mark.parametrize("state", ["In Review", "Done", "Unknown"])
def test_structure_distinguishes_invalid_and_terminal_states(state):
    story = StoryStructure(
        identifier="COM-101",
        parent="COM-100",
        state=state,
        priority=2,
        description="## 2. Acceptance Criteria\nSearch works\n## Test Plan\nRun it",
    )
    result = readiness_checklist(story)
    if state == "Unknown":
        item = _item(result, "invalid_state")
        assert item["blocking"] is True
        assert item["passed"] is False
        assert result["ready"] is False
    else:
        assert len(result["items"]) == 6
        assert result["ready"] is True
