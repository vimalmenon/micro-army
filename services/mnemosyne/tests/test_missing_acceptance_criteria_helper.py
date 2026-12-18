import copy

from services.mnemosyne.src.models import (
    find_main_stories_missing_acceptance_criteria,
    find_stories_missing_acceptance_criteria,
)


def test_missing_field_empty_string_and_empty_list_are_candidates():
    stories = [
        {"id": "S-1"},
        {"id": "S-2", "parent": None, "acceptance_criteria": ""},
        {"id": "S-3", "parent": "", "acceptance_criteria": "   "},
        {"id": "S-4", "parent": "   ", "acceptance_criteria": []},
        {"id": "S-5", "parent_id": None, "acceptance_criteria": ["", "  "]},
        {"id": "S-6", "parent_id": "", "acceptance_criteria": None},
        {"id": "S-7", "parent_id": "   ", "acceptance_criteria": ("", "  ")},
        {"id": "S-8", "acceptance_criteria": ()},
        {"id": "S-9", "acceptance_criteria": "Done"},
        {"id": "S-10", "acceptance_criteria": ["Done"]},
        {"id": "S-11", "acceptance_criteria": ["", "Do it"]},
        {"id": "S-12", "parent": "MAIN-1"},
        {"id": "S-13", "parent": "MAIN-1", "acceptance_criteria": []},
        {"id": "S-14", "parent_id": "MAIN-1"},
        None,
        "not a story",
    ]
    snapshot = copy.deepcopy(stories)

    candidates = find_main_stories_missing_acceptance_criteria(stories)

    assert [story["id"] for story in candidates] == [
        "S-1",
        "S-2",
        "S-3",
        "S-4",
        "S-5",
        "S-6",
        "S-7",
        "S-8",
    ]
    assert stories == snapshot
    assert candidates is not stories


def test_returns_empty_for_no_candidates_or_empty_input():
    stories = [
        {"id": "S-1", "acceptance_criteria": "Done"},
        {"id": "S-2", "acceptance_criteria": ["Done"]},
    ]

    assert find_main_stories_missing_acceptance_criteria(stories) == []
    assert find_main_stories_missing_acceptance_criteria([]) == []


def test_populated_cases_excluded_and_alias_matches():
    missing = {"id": "S-2"}
    stories = [
        {"id": "S-1", "acceptance_criteria": " Done "},
        missing,
        {"id": "S-3", "acceptance_criteria": ("", "Done")},
    ]
    snapshot = copy.deepcopy(stories)

    assert (
        find_stories_missing_acceptance_criteria
        is find_main_stories_missing_acceptance_criteria
    )
    assert find_stories_missing_acceptance_criteria(stories) == [missing]
    assert stories == snapshot
