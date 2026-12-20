import pytest
from pydantic import ValidationError
from story_structure import (
    PLACEHOLDER_ACCEPTANCE_CRITERIA,
    PLACEHOLDER_ACCEPTANCE_CRITERIA_MARKER,
    StoryStructure,
    has_real_acceptance_criteria,
    is_placeholder_acceptance_criteria,
    validate_story_structure,
)


def assert_blocking(result, expected):
    assert result.compliant is False
    assert all(violation.blocking is True for violation in result.violations)
    assert result.blocking_violations == result.violations
    assert {
        violation.code: violation.field for violation in result.violations
    } == expected


@pytest.mark.parametrize("criteria", [None, "", " \t ", [], [" ", "\n"], (" ",)])
def test_main_story_requires_nonempty_acceptance_criteria(criteria):
    result = validate_story_structure(
        {
            "identifier": "COM-1",
            "sub_stories": ["COM-2"],
            "acceptance_criteria": criteria,
        }
    )

    assert_blocking(result, {"missing_acceptance_criteria": "acceptance_criteria"})


@pytest.mark.parametrize("state", ["Backlog", " blocked "])
def test_placeholder_only_criteria_block_story_structure(state):
    result = validate_story_structure(
        {
            "identifier": "COM-1",
            "state": state,
            "children": ["COM-2"],
            "specs": {"acceptance_criteria": [PLACEHOLDER_ACCEPTANCE_CRITERIA, " "]},
        }
    )
    expected = {
        "missing_acceptance_criteria": "acceptance_criteria",
        "placeholder_acceptance_criteria": "acceptance_criteria",
    }
    if result.state == "Blocked":
        expected["blocked_placeholder_acceptance_criteria"] = "acceptance_criteria"
    assert_blocking(result, expected)


@pytest.mark.parametrize(
    "criteria, placeholder, real",
    [
        (PLACEHOLDER_ACCEPTANCE_CRITERIA, True, False),
        (["", PLACEHOLDER_ACCEPTANCE_CRITERIA], True, False),
        ((PLACEHOLDER_ACCEPTANCE_CRITERIA, "Verify the result"), False, True),
        (PLACEHOLDER_ACCEPTANCE_CRITERIA_MARKER.lower(), False, True),
        ([], False, False),
        ([" "], False, False),
    ],
)
def test_classify_acceptance_criteria(criteria, placeholder, real):
    assert is_placeholder_acceptance_criteria(criteria) is placeholder
    assert has_real_acceptance_criteria(criteria) is real


def test_main_story_requires_children_even_with_acceptance_criteria():
    result = validate_story_structure(
        {"identifier": "COM-1", "parent": " ", "acceptance_criteria": "Criterion"}
    )

    assert result.role == "main"
    assert_blocking(result, {"unparented_story": "sub_stories"})
    assert "no parent and no sub-stories" in result.violations[0].message


def test_missing_children_and_criteria_are_reported_independently():
    result = validate_story_structure({"identifier": "COM-1", "children": None})

    assert_blocking(
        result,
        {
            "unparented_story": "sub_stories",
            "missing_acceptance_criteria": "acceptance_criteria",
        },
    )


@pytest.mark.parametrize(
    "criteria", [" Criterion ", [" ", "Criterion"], ("Criterion",)]
)
def test_main_story_accepts_implicit_and_explicit_child_links(criteria):
    result = validate_story_structure(
        {
            "identifier": "COM-1",
            "sub_stories": [
                "COM-2",
                {"identifier": "COM-3"},
                StoryStructure(identifier="COM-4", parent="COM-1"),
            ],
            "acceptance_criteria": criteria,
        }
    )

    assert result.identifier == "COM-1"
    assert result.role == "main"
    assert result.compliant is True
    assert result.violations == result.blocking_violations == []


@pytest.mark.parametrize(
    ("child", "child_id"),
    [
        ({"identifier": "COM-2", "parent_id": "COM-3"}, "COM-2"),
        ({"identifier": "COM-2", "parent": "COM-2"}, "COM-2"),
        (StoryStructure(identifier="COM-2", parent="com-1"), "COM-2"),
        (" COM-1 ", " COM-1 "),
        ({"identifier": "COM-1", "parent": "COM-1"}, "COM-1"),
    ],
)
def test_main_story_rejects_mismatched_and_self_links(child, child_id):
    result = validate_story_structure(
        {"identifier": "COM-1", "children": [child], "acceptance_criteria": "Criterion"}
    )

    assert_blocking(result, {"invalid_child_linkage": "sub_stories"})
    assert repr(child_id) in result.violations[0].message
    assert "'COM-1'" in result.violations[0].message


@pytest.mark.parametrize("children", [["COM-2", "COM-2"], ["COM-2", " COM-2 "]])
def test_main_story_rejects_duplicate_child_ids(children):
    result = validate_story_structure(
        {
            "identifier": "COM-1",
            "acceptance_criteria": "Criterion",
            "sub_stories": children,
        }
    )

    assert_blocking(result, {"invalid_child_linkage": "sub_stories"})
    assert len(result.violations) == 1


def test_main_story_rejects_duplicate_child_identifiers_child_key():
    result = validate_story_structure(
        {
            "identifier": "COM-1",
            "children": ["COM-2", " COM-2 "],
            "acceptance_criteria": "AC",
        }
    )
    assert_blocking(result, {"invalid_child_linkage": "sub_stories"})


@pytest.mark.parametrize(
    "parent", [{"parent": "COM-1"}, {"parent_id": "  COM-1  "}, {"parent": "com-2"}]
)
def test_sub_story_needs_neither_children_nor_acceptance_criteria(parent):
    result = validate_story_structure({"identifier": "COM-2", **parent})

    assert result.role == "sub-story"
    assert result.compliant is True
    assert result.violations == []


def test_sub_story_cannot_be_its_own_parent():
    result = validate_story_structure({"identifier": " COM-2", "parent_id": " COM-2 "})

    assert result.role == "sub-story"
    assert_blocking(result, {"invalid_parent": "parent"})


@pytest.mark.parametrize("state", ["In Review", " in review "])
def test_in_review_is_valid_and_non_terminal(state):
    result = validate_story_structure(
        StoryStructure(identifier="COM-2", parent="COM-1", status=state)
    )

    assert result.state == "In Review"
    assert result.state_valid is True
    assert result.terminal is False
    assert result.compliant is True
    assert result.violations == []


@pytest.mark.parametrize("state", ["Done", "Canceled", "Duplicate", "Archived"])
def test_terminal_states_are_valid(state):
    result = validate_story_structure(
        {"identifier": "COM-2", "parent": "COM-1", "state": state}
    )

    assert result.state == state
    assert result.state_valid is True
    assert result.terminal is True
    assert result.compliant is True


@pytest.mark.parametrize(
    ("state", "normalized"), [(" Not a state ", "Not a state"), (" ", "")]
)
def test_invalid_states_are_blocking(state, normalized):
    result = validate_story_structure(
        {"identifier": "COM-2", "parent": "COM-1", "status": state}
    )

    assert result.state == normalized
    assert result.state_valid is False
    assert result.terminal is False
    assert_blocking(result, {"invalid_state": "state"})
    assert repr(normalized) in result.violations[0].message


def test_model_preserves_aliases_extras_and_child_fields():
    story = StoryStructure.model_validate(
        {
            "identifier": "COM-1",
            "status": "Ready",
            "parent_id": " ",
            "priority": 2,
            "children": {
                "identifier": "COM-2",
                "parent_id": " COM-1 ",
                "title": "Child title",
                "state": "Done",
            },
            "specs": {"acceptance_criteria": [" ", "Criterion"]},
        }
    )

    assert story.state == "Ready"
    assert story.parent is None
    assert story.model_extra == {"priority": 2}
    (child,) = story.sub_stories
    assert (child.identifier, child.parent, child.title, child.state) == (
        "COM-2",
        "COM-1",
        "Child title",
        "Done",
    )
    assert validate_story_structure(story).compliant is True


@pytest.mark.parametrize(
    "children",
    [
        "COM-2",
        ("COM-2",),
        {"identifier": "COM-2", "parent_id": "COM-1"},
        [StoryStructure(identifier="COM-2", parent="COM-1")],
    ],
)
def test_overrides_replace_story_values_without_mutating_input(children):
    story = StoryStructure.model_validate(
        {
            "identifier": "COM-1",
            "sub_story_ids": "COM-3",
            "acceptance_criteria": " ",
            "specs": {
                "acceptance_criteria": "Not used when the top-level value is set"
            },
        }
    )
    assert_blocking(
        validate_story_structure(story),
        {"missing_acceptance_criteria": "acceptance_criteria"},
    )

    result = validate_story_structure(
        story, sub_stories=children, acceptance_criteria="Override"
    )
    assert result.compliant is True
    assert story.acceptance_criteria == " "
    assert [child.identifier for child in story.sub_stories] == ["COM-3"]
    assert story.sub_stories[0].parent is None


def test_empty_overrides_do_not_fall_back():
    result = validate_story_structure(
        {
            "identifier": "COM-1",
            "sub_story_ids": ["COM-2"],
            "specs": {"acceptance_criteria": "Criterion"},
        },
        sub_stories=[],
        acceptance_criteria=[],
    )

    assert_blocking(
        result,
        {
            "unparented_story": "sub_stories",
            "missing_acceptance_criteria": "acceptance_criteria",
        },
    )


def test_model_rejects_malformed_children_instead_of_dropping_them():
    with pytest.raises(ValidationError) as error:
        StoryStructure.model_validate({"identifier": "COM-1", "children": 42})

    assert error.value.errors()[0]["loc"] == ("children",)
