import copy

from services.mnemosyne.src.models import find_orphan_stories


def _story(story_id, parent="MAIN-1"):
    return {
        "app": "story",
        "id": story_id,
        "identifier": story_id,
        "acceptance_criteria": "Done",
        "parent": parent,
    }


def test_find_orphan_stories_returns_only_missing_or_empty_parent():
    stories = [
        _story("S-1", "MAIN-1"),
        _story("S-2", None),
        _story("S-3", ""),
        _story("S-4", "   "),
        {
            "app": "story",
            "id": "S-5",
            "identifier": "S-5",
            "acceptance_criteria": "Done",
        },
    ]
    snapshot = copy.deepcopy(stories)

    orphans = find_orphan_stories(stories)

    assert [story["id"] for story in orphans] == ["S-2", "S-3", "S-4", "S-5"]
    assert stories == snapshot
    assert orphans is not stories


def test_find_orphan_stories_returns_empty_list_when_all_parented():
    stories = [_story("S-1", "MAIN-1"), _story("S-2", "MAIN-2")]

    assert find_orphan_stories(stories) == []


def test_find_orphan_stories_does_not_mutate_records_and_supports_parent_id():
    stories = [
        {"id": "S-1", "parent_id": None, "acceptance_criteria": ""},
        {"id": "S-2", "parent_id": "MAIN-1", "acceptance_criteria": "Done"},
        {"id": "MAIN", "parent_id": None, "main_story": True},
    ]
    snapshot = copy.deepcopy(stories)

    orphans = find_orphan_stories(stories)

    assert [story["id"] for story in orphans] == ["S-1"]
    assert stories == snapshot


def test_find_orphan_stories_empty_input():
    assert find_orphan_stories([]) == []
