"""Tests for the main-story workstream helpers (po.py)."""

import asyncio
from unittest.mock import ANY, AsyncMock, call, patch

import pytest
from athena_client import UpstreamError
from po import (
    NotReadyError,
    _prioritize_started_main_children,
    _started_main_story_ids,
    main_story_merge_ready,
    main_story_workstream,
    pick_main_story,
)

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


def test_started_main_story_ids_includes_ready_in_progress_and_in_review_parents():
    items = [
        _story("MAIN-B"),
        _story("MAIN-A"),
        _story("MAIN-C"),
        _story("CHILD-B", "Ready", parent="MAIN-B"),
        _story("CHILD-A", "In Progress", parent="MAIN-A"),
        _story("CHILD-C", "In Review", parent="MAIN-C"),
    ]

    assert _started_main_story_ids(items) == {"MAIN-A", "MAIN-B", "MAIN-C"}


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
            {"identifier": "A-1", "title": "Story A-1", "state": "Done", "priority": 1, "labels": []},
            {
                "identifier": "A-2",
                "title": "Story A-2",
                "state": "In Progress",
                "priority": 1,
                "labels": [],
            },
            {
                "identifier": "A-4",
                "title": "Story A-4",
                "state": "Archived",
                "priority": 2,
                "labels": [],
            },
            {
                "identifier": "A-3",
                "title": "Story A-3",
                "state": "Todo",
                "priority": None,
                "labels": [],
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
            "labels": [],
        },
        {
            "identifier": "LEAF-C",
            "title": "Story LEAF-C",
            "state": "Todo",
            "priority": 2,
            "labels": [],
        },
        {"identifier": "LEAF-A", "title": "", "state": None, "priority": None, "labels": []},
        {
            "identifier": "LEAF-D",
            "title": "Story LEAF-D",
            "state": "Todo",
            "priority": "1",
            "labels": [],
        },
    ]


def test_prioritize_started_main_children_leaves_todo_workstream_order_unchanged():
    main = _story("PO-1")
    child = _story("PO-2", parent="PO-1")
    standalone = _story("PO-3", state="Ready")
    active = [standalone, child]

    result = _prioritize_started_main_children(active, [main, child, standalone])

    assert result == [standalone, child]


def test_prioritize_started_main_children_moves_ready_child_ahead_of_standalone():
    main = _story("PO-1")
    sibling = _story("PO-2", state="In Progress", parent="PO-1")
    child = _story("PO-3", state="Ready", parent="PO-1")
    standalone = _story("PO-4", state="Ready")

    result = _prioritize_started_main_children(
        [standalone, child], [main, sibling, child, standalone]
    )

    assert result == [child, standalone]


def test_prioritize_started_main_children_preserves_sibling_order():
    main = _story("PO-1")
    first = _story("PO-3", state="Ready", priority=3, parent="PO-1")
    second = _story("PO-2", state="Ready", priority=1, parent="PO-1")
    standalone = _story("PO-4", state="Ready")

    result = _prioritize_started_main_children(
        [standalone, first, second], [main, second, first, standalone]
    )

    assert result == [first, second, standalone]


def test_prioritize_started_main_children_does_not_promote_done_children():
    main = _story("PO-1")
    done = _story("PO-2", state="Done", parent="PO-1")
    ready = _story("PO-3", state="Ready", parent="PO-1")
    standalone = _story("PO-4", state="Ready")

    result = _prioritize_started_main_children(
        [standalone, done, ready], [main, done, ready, standalone]
    )

    assert result == [ready, standalone, done]


def test_prioritize_started_main_children_leaves_standalone_only_list_unchanged():
    active = [_story("PO-2", state="Ready"), _story("PO-1", state="Ready")]

    result = _prioritize_started_main_children(active, active)

    assert result == active


@pytest.mark.parametrize("fail_branch_write", [False, True])
def test_pick_main_story_orders_children_and_tolerates_branch_write_failure(
    fail_branch_write, caplog
):
    items = [
        _story("MAIN", parent="MAIN"),
        _story("CHILD-C", priority="1", parent="MAIN"),
        _story("CHILD-B", priority=2, parent="MAIN"),
        _story("CHILD-A", priority=2, parent="MAIN"),
        _story("CHILD-D", state="Done", priority=1, parent="MAIN"),
        _story("CHILD-QA", state=" in review ", priority=1, parent="MAIN"),
        _story("UNRELATED", priority=1, parent="OTHER"),
    ]
    branch_error = RuntimeError("Clio unavailable") if fail_branch_write else None

    with (
        patch("po.get_backlog", AsyncMock(return_value=items)),
        patch("po.put_item", AsyncMock(side_effect=branch_error)) as put_item,
        patch("po.list_story_specs", new=AsyncMock(return_value=[])),
        patch("po._check_ready"),
        patch("po.update_state", AsyncMock()) as update_state,
        patch("po._auto_assign_story", AsyncMock()) as auto_assign,
        patch("po._record_agent", AsyncMock()) as record_agent,
        patch("po._audit", AsyncMock()) as audit,
    ):
        result = asyncio.run(
            pick_main_story("MAIN", assignee_email="po@example.com", agent="copilot")
        )

    child_ids = ["CHILD-D", "CHILD-QA", "CHILD-A", "CHILD-B", "CHILD-C"]
    picked_ids = ["MAIN", "CHILD-A", "CHILD-B", "CHILD-C"]
    assert result == {
        "identifier": "MAIN",
        "branch": "feat/main",
        "children": child_ids,
        "state": "Ready",
    }
    put_item.assert_awaited_once_with(
        "po",
        "branch:MAIN",
        identifier="MAIN",
        branch="feat/main",
        sub_stories=child_ids,
        created_at=ANY,
        updated_at=ANY,
    )
    assert update_state.await_args_list == [
        call(story_id, "Ready") for story_id in picked_ids
    ]
    assert auto_assign.await_args_list == [
        call(story_id, "po@example.com") for story_id in picked_ids
    ]
    assert record_agent.await_args_list == [
        call(story_id, "picked_by_agent", "copilot") for story_id in picked_ids
    ]
    assert audit.await_args_list == [
        call("main_story_pick", story_id) for story_id in picked_ids
    ]
    if fail_branch_write:
        assert "failed to record branch for MAIN: Clio unavailable" in caplog.text


def test_pick_main_story_rejects_review_before_recording_branch():
    with (
        patch("po.get_backlog", AsyncMock(return_value=[_story("MAIN", "In Review")])),
        patch("po.put_item", AsyncMock()) as put_item,
        patch("po.update_state", AsyncMock()) as update_state,
        pytest.raises(UpstreamError, match="awaiting QA sign-off; cannot pick"),
    ):
        asyncio.run(pick_main_story("MAIN"))
    put_item.assert_not_awaited()
    update_state.assert_not_awaited()


def test_pick_main_story_preflights_every_child_using_one_snapshot():
    description = (
        "## Acceptance criteria\nAC\n## Test Plan\nTest\n## Dependencies\nNone"
    )
    items = [
        {**_story("MAIN", priority=2), "description": description},
        {**_story("A", priority=1, parent="MAIN"), "description": description},
        {**_story("B", parent="MAIN"), "description": description},
    ]
    with (
        patch("po.get_backlog", new=AsyncMock(return_value=items)) as backlog,
        patch("po.list_story_specs", new=AsyncMock(return_value=[])) as specs,
        patch("po.put_item", new=AsyncMock()) as branch,
        patch("po.update_state", new=AsyncMock()) as state,
        patch("po._auto_assign_story", new=AsyncMock()) as assign,
        pytest.raises(NotReadyError, match="Sized"),
    ):
        asyncio.run(pick_main_story("MAIN"))
    backlog.assert_awaited_once()
    specs.assert_awaited_once()
    branch.assert_not_awaited()
    state.assert_not_awaited()
    assign.assert_not_awaited()


def test_pick_main_story_raises_for_unknown_identifier():
    with (
        patch(
            "po.get_backlog",
            AsyncMock(return_value=[_story("CHILD", parent="MISSING")]),
        ),
        patch("po.put_item", AsyncMock()) as put_item,
        patch("po.update_state", AsyncMock()) as update_state,
        pytest.raises(UpstreamError, match="^story MISSING not found$"),
    ):
        asyncio.run(pick_main_story("MISSING"))

    put_item.assert_not_awaited()
    update_state.assert_not_awaited()


@pytest.mark.parametrize(
    ("states", "ready", "done", "pending"),
    [
        (["Done", "Archived"], True, 2, []),
        (["Done", "Ready", "Blocked"], False, 1, ["CHILD-1", "CHILD-2"]),
        ([], False, 0, []),
    ],
    ids=["all-terminal", "pending-children", "no-children"],
)
def test_main_story_merge_ready(states, ready, done, pending):
    items = [_story("MAIN", parent="MAIN")] + [
        _story(f"CHILD-{index}", state=state, parent="MAIN")
        for index, state in enumerate(states)
    ]

    with patch("po.get_backlog", AsyncMock(return_value=items)):
        result = asyncio.run(main_story_merge_ready("MAIN"))

    assert result == {
        "identifier": "MAIN",
        "ready": ready,
        "total_children": len(states),
        "done_children": done,
        "pending": pending,
    }


def test_epic_qa_checklist_result_returns_checklist(monkeypatch):
    from po import epic_qa_checklist_result

    backlog = [
        {"identifier": "EPIC-1", "description": "## Acceptance Criteria\n\n- Epic AC"},
        {"identifier": "C-1", "parent": "EPIC-1", "state": "Done", "description": "## Acceptance Criteria\n\n- AC1"},
        {"identifier": "C-2", "parent": "EPIC-1", "state": "Done", "description": "## Acceptance Criteria\n\n- AC2"},
    ]
    monkeypatch.setattr("po.get_backlog", AsyncMock(return_value=backlog))
    monkeypatch.setattr("po._load_story_specs_item", AsyncMock(return_value={}))

    result = asyncio.run(epic_qa_checklist_result("EPIC-1"))
    assert result["ready"] is True
    assert result["total_children"] == 2
    assert result["done_children"] == 2


def test_epic_qa_checklist_result_not_found(monkeypatch):
    from po import epic_qa_checklist_result

    monkeypatch.setattr("po.get_backlog", AsyncMock(return_value=[]))
    with pytest.raises(UpstreamError, match="epic NOT-FOUND not found"):
        asyncio.run(epic_qa_checklist_result("NOT-FOUND"))


def test_epic_qa_checklist_endpoint_returns_checklist(client, headers, monkeypatch):
    backlog = [
        {"identifier": "EPIC-1", "description": "## Acceptance Criteria\n\n- Epic AC"},
        {"identifier": "C-1", "parent": "EPIC-1", "state": "Done", "description": "## Acceptance Criteria\n\n- AC1"},
    ]
    monkeypatch.setattr("po.get_backlog", AsyncMock(return_value=backlog))
    monkeypatch.setattr("po._load_story_specs_item", AsyncMock(return_value={}))

    resp = client.get("/po/story/EPIC-1/epic-qa-checklist", headers=headers)
    assert resp.status_code == 200
    data = resp.json()
    assert data["ready"] is True
    assert data["total_children"] == 1
    assert data["done_children"] == 1


def test_epic_qa_checklist_endpoint_not_found(client, headers, monkeypatch):
    monkeypatch.setattr("po.get_backlog", AsyncMock(return_value=[]))

    resp = client.get("/po/story/NOT-FOUND/epic-qa-checklist", headers=headers)
    assert resp.status_code == 404
