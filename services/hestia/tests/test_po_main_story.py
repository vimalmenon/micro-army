"""Tests for the main-story workstream helpers (po.py)."""

from po import _started_main_story_ids, main_story_workstream


def _story(identifier, state="Todo", priority=None, parent=None):
    return {
        "identifier": identifier,
        "title": f"Story {identifier}",
        "state": state,
        "priority": priority,
        "parent": parent,
    }


def test_started_main_story_ids_without_children():
    assert _started_main_story_ids([_story("MAIN", "In Progress")]) == set()


def test_started_main_story_ids_ignores_unstarted_children():
    items = [_story("MAIN", "Ready")] + [
        _story(f"CHILD-{index}", state, parent="MAIN")
        for index, state in enumerate(("Todo", "Backlog", "Done", "Blocked"))
    ]

    assert _started_main_story_ids(items) == set()


def test_started_main_story_ids_includes_ready_and_in_progress_parents():
    items = [
        _story("MAIN-B"),
        _story("MAIN-A"),
        _story("CHILD-B", "Ready", parent="MAIN-B"),
        _story("CHILD-A", "In Progress", parent="MAIN-A"),
    ]

    assert _started_main_story_ids(items) == {"MAIN-A", "MAIN-B"}


def test_main_story_workstream_groups_and_summarizes_children():
    items = [
        _story("MAIN-C"),
        _story("A-3", "Todo", parent="MAIN-A"),
        _story("MAIN-B"),
        _story("C-1", "Ready", parent="MAIN-C"),
        _story("A-2", "In Progress", 1, "MAIN-A"),
        _story("B-1", "Done", parent="MAIN-B"),
        _story("A-1", "Done", 1, "MAIN-A"),
        _story("A-4", "Archived", 2, "MAIN-A"),
        _story("B-2", "Done", parent="MAIN-B"),
        _story("MAIN-A"),
    ]

    result = main_story_workstream(items)

    assert [story["identifier"] for story in result["main_stories"]] == [
        "MAIN-A",
        "MAIN-B",
        "MAIN-C",
    ]
    mixed, done, ready = result["main_stories"]
    assert mixed == {
        "identifier": "MAIN-A",
        "title": "Story MAIN-A",
        "children": [
            {"identifier": "A-1", "title": "Story A-1", "state": "Done", "priority": 1},
            {
                "identifier": "A-2",
                "title": "Story A-2",
                "state": "In Progress",
                "priority": 1,
            },
            {
                "identifier": "A-4",
                "title": "Story A-4",
                "state": "Archived",
                "priority": 2,
            },
            {
                "identifier": "A-3",
                "title": "Story A-3",
                "state": "Todo",
                "priority": None,
            },
        ],
        "started": True,
        "total_children": 4,
        "done_children": 2,
    }
    assert done["started"] is False
    assert done["done_children"] == done["total_children"] == 2
    assert ready["started"] is True
    assert result["started_main_story_ids"] == ["MAIN-A", "MAIN-C"]


def test_main_story_workstream_sorts_only_standalone_leaves_as_orphans():
    items = [
        _story("MAIN", priority=1),
        _story("LEAF-D", priority="1"),
        _story("LEAF-C", priority=2),
        _story("CHILD", parent="MAIN"),
        {"identifier": "LEAF-A", "priority": None},
        _story("LEAF-B", priority=2),
        _story("DANGLING", parent="MISSING"),
    ]

    assert main_story_workstream(items)["orphans"] == [
        {
            "identifier": "LEAF-B",
            "title": "Story LEAF-B",
            "state": "Todo",
            "priority": 2,
        },
        {
            "identifier": "LEAF-C",
            "title": "Story LEAF-C",
            "state": "Todo",
            "priority": 2,
        },
        {"identifier": "LEAF-A", "title": "", "state": None, "priority": None},
        {
            "identifier": "LEAF-D",
            "title": "Story LEAF-D",
            "state": "Todo",
            "priority": "1",
        },
    ]
