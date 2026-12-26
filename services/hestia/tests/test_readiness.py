"""Tests for backlog readiness checks."""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest
import httpx
from po import backlog_readiness
from readiness import readiness_checklist
from sophia_models import ReadinessResponse
from story_structure import StoryStructure

def _full_description() -> str:
    return """
## 1. Context
Context
## 2. Acceptance Criteria
Criteria
## 3. Test Plan
Tests
## 4. Definition of Done
Done
## 5. Dependencies
Dependencies
"""


def _backlog() -> list[dict]:
    return [
        {
            "identifier": "COM-100",
            "title": "Active epic",
            "parent": None,
            "priority": None,
            "state": "Todo",
            "labels": ["epic"],
        },
        {
            "identifier": "COM-101",
            "title": "Ready story",
            "description": _full_description(),
            "parent": "COM-100",
            "priority": 2,
            "state": "Todo",
            "url": "https://linear.app/story/COM-101",
        },
        {
            "identifier": "COM-102",
            "title": "Incomplete story",
            "description": "## 1. Context\nContext\n## 2. Acceptance Criteria\nCriteria",
            "parent": "COM-100",
            "priority": 1,
            "state": "Todo",
            "url": "https://linear.app/story/COM-102",
        },
        {
            "identifier": "COM-103",
            "title": "Orphan story",
            "description": _full_description(),
            "parent": None,
            "priority": 3,
            "state": "Todo",
            "url": "https://linear.app/story/COM-103",
        },
        {
            "identifier": "COM-104",
            "title": "Finished story",
            "description": _full_description(),
            "parent": "COM-100",
            "priority": 1,
            "state": "Done",
        },
        {
            "identifier": "COM-105",
            "title": "Canceled story",
            "description": _full_description(),
            "parent": "COM-100",
            "priority": 1,
            "state": "Canceled",
        },
    ]


def test_ready_story_with_full_description_and_active_epic():
    with (
        patch("po.get_backlog", new=AsyncMock(return_value=_backlog())),
        patch("po.list_story_specs", new=AsyncMock(return_value=[])),
    ):
        result = asyncio.run(backlog_readiness())
    story = next(
        story for story in result["stories"] if story["identifier"] == "COM-101"
    )
    assert story["missing_sections"] == []
    assert story["epic_linked"] is True
    assert story["ready"] is True


def test_story_missing_sections_reports_missing_keys():
    with (
        patch("po.get_backlog", new=AsyncMock(return_value=_backlog())),
        patch("po.list_story_specs", new=AsyncMock(return_value=[])),
    ):
        result = asyncio.run(backlog_readiness())
    story = next(
        story for story in result["stories"] if story["identifier"] == "COM-102"
    )
    assert story["missing_sections"] == [
        "test_plan",
        "definition_of_done",
        "dependencies",
    ]
    assert story["ready"] is False


def test_orphan_is_not_epic_linked_or_ready():
    with (
        patch("po.get_backlog", new=AsyncMock(return_value=_backlog())),
        patch("po.list_story_specs", new=AsyncMock(return_value=[])),
    ):
        result = asyncio.run(backlog_readiness())
    story = next(
        story for story in result["stories"] if story["identifier"] == "COM-103"
    )
    assert story["epic_linked"] is False
    assert story["ready"] is False


def test_terminal_stories_and_epic_headers_are_excluded():
    with (
        patch("po.get_backlog", new=AsyncMock(return_value=_backlog())),
        patch("po.list_story_specs", new=AsyncMock(return_value=[])),
    ):
        result = asyncio.run(backlog_readiness())
    identifiers = [story["identifier"] for story in result["stories"]]
    assert identifiers == ["COM-101", "COM-102", "COM-103"]
    assert "COM-100" not in identifiers
    assert "COM-104" not in identifiers
    assert "COM-105" not in identifiers


def test_summary_totals_add_up():
    with (
        patch("po.get_backlog", new=AsyncMock(return_value=_backlog())),
        patch("po.list_story_specs", new=AsyncMock(return_value=[])),
    ):
        result = asyncio.run(backlog_readiness())
    assert result["summary"] == {"total": 3, "ready": 1, "needs_work": 2}


def test_stories_include_readiness_checklists():
    with (
        patch("po.get_backlog", new=AsyncMock(return_value=_backlog())),
        patch("po.list_story_specs", new=AsyncMock(return_value=[])),
    ):
        result = asyncio.run(backlog_readiness())

    ready_story = next(
        story for story in result["stories"] if story["identifier"] == "COM-101"
    )
    incomplete_story = next(
        story for story in result["stories"] if story["identifier"] == "COM-102"
    )
    assert len(ready_story["checklist"]) == 6
    assert ready_story["checklist"]
    assert any(not item["passed"] for item in incomplete_story["checklist"])


@pytest.mark.parametrize("as_model", [False, True])
def test_embedded_children_are_used_unless_explicitly_overridden(as_model):
    story = {
        "identifier": "MAIN",
        "state": "Todo",
        "priority": 1,
        "description": _full_description(),
        "children": ["CHILD"],
    }
    if as_model:
        story = StoryStructure.model_validate(story)
    assert readiness_checklist(story)["ready"]
    checks = readiness_checklist(story, children=[])["items"]
    assert {item["key"] for item in checks if not item["passed"]} == {
        "breakdown",
        "unparented_story",
    }


def test_readiness_includes_main_and_self_parented_stories_with_nullable_fields():
    backlog = [
        {
            "identifier": "MAIN",
            "state": "Todo",
            "title": None,
            "priority": 1,
            "description": _full_description(),
        },
        {"identifier": "CHILD", "state": None, "title": None, "parent": "MAIN"},
        {
            "identifier": "SELF",
            "state": "Todo",
            "title": "Self",
            "parent": "SELF",
            "priority": 1,
            "description": _full_description(),
        },
    ]
    with (
        patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
        patch("po.list_story_specs", new=AsyncMock(return_value=[])),
    ):
        response = ReadinessResponse.model_validate(asyncio.run(backlog_readiness()))
    stories = {story.identifier: story for story in response.stories}
    assert stories["MAIN"].ready and stories["MAIN"].epic_linked
    assert "invalid_state" in {item.key for item in stories["CHILD"].checklist}
    assert {item.key for item in stories["SELF"].checklist if not item.passed} == {
        "breakdown",
        "invalid_parent",
    }


@pytest.mark.parametrize(
    "outage", [httpx.ConnectError("unavailable"), httpx.Response(503)]
)
def test_readiness_returns_502_when_specs_are_unavailable(
    client, admin_headers, outage
):
    with (
        patch("po.get_backlog", new=AsyncMock(return_value=_backlog())),
        patch("clio_client.httpx.AsyncClient") as clio,
    ):
        post = clio.return_value.__aenter__.return_value.post
        if isinstance(outage, Exception):
            post.side_effect = outage
        else:
            post.return_value = outage
        response = client.get("/po/readiness", headers=admin_headers)
    assert response.status_code == 502
    assert "clio query items" in response.json()["detail"]


@pytest.mark.parametrize(
    ("description", "expected_codes"),
    [
        (_full_description(), {"unparented_story"}),
        ("## 3. Test Plan\nTests", {"unparented_story", "missing_acceptance_criteria"}),
    ],
)
def test_readiness_reports_structure_blockers_and_keeps_in_review_active(
    description, expected_codes
):
    backlog = _backlog()
    backlog[1]["state"] = "In Review"
    backlog[3]["description"] = description
    with (
        patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
        patch("po.list_story_specs", new=AsyncMock(return_value=[])),
    ):
        response = ReadinessResponse.model_validate(asyncio.run(backlog_readiness()))
    stories = {story.identifier: story for story in response.stories}

    review_story = stories["COM-101"]
    assert review_story.state == "In Review"
    assert review_story.ready is True
    assert len(review_story.checklist) == 6
    orphan = stories["COM-103"]
    assert orphan.epic_linked is False
    assert orphan.ready is False
    blockers = [
        item for item in orphan.checklist if item.label.startswith("Story structure:")
    ]
    assert {item.key for item in blockers} == expected_codes
    assert all(item.blocking and not item.passed for item in blockers)


def test_epic_qa_checklist_all_children_done_with_ac():
    from readiness import epic_qa_checklist

    epic = {"identifier": "EPIC-1", "description": "## Acceptance Criteria\n\n- Epic-level AC"}
    children = [
        {"identifier": "C-1", "state": "Done", "description": "## Acceptance Criteria\n\n- AC1"},
        {"identifier": "C-2", "state": "Done", "description": "## Acceptance Criteria\n\n- AC2"},
    ]
    result = epic_qa_checklist(epic, children)
    assert result["ready"] is True
    assert result["total_children"] == 2
    assert result["done_children"] == 2
    assert all(item["passed"] for item in result["items"])


def test_epic_qa_checklist_not_all_children_done():
    from readiness import epic_qa_checklist

    epic = {"identifier": "EPIC-1", "description": "## Acceptance Criteria\n\n- Epic AC"}
    children = [
        {"identifier": "C-1", "state": "Done", "description": "## Acceptance Criteria\n\n- AC1"},
        {"identifier": "C-2", "state": "In Progress", "description": "## Acceptance Criteria\n\n- AC2"},
    ]
    result = epic_qa_checklist(epic, children)
    assert result["ready"] is False
    assert result["done_children"] == 1
    assert not any(item["key"] == "all_children_done" and item["passed"] for item in result["items"])


def test_epic_qa_checklist_children_missing_ac():
    from readiness import epic_qa_checklist

    epic = {"identifier": "EPIC-1", "description": "## Acceptance Criteria\n\n- Epic AC"}
    children = [
        {"identifier": "C-1", "state": "Done", "description": "## Acceptance Criteria\n\n- AC1"},
        {"identifier": "C-2", "state": "Done", "description": "No AC section"},
    ]
    result = epic_qa_checklist(epic, children)
    assert result["ready"] is False
    assert not any(item["key"] == "children_have_ac" and item["passed"] for item in result["items"])


def test_epic_qa_checklist_placeholder_ac_regression():
    from readiness import epic_qa_checklist

    epic = {"identifier": "EPIC-1", "description": "## Acceptance Criteria\n\n- Epic AC"}
    children = [
        {"identifier": "C-1", "state": "Done", "description": "## Acceptance Criteria\n\n- AC1"},
        {"identifier": "C-2", "state": "Done", "description": "## Acceptance Criteria\n\n- Placeholder"},
    ]
    result = epic_qa_checklist(epic, children)
    assert result["ready"] is False
    assert not any(item["key"] == "no_regressions" and item["passed"] for item in result["items"])


def test_epic_qa_checklist_missing_epic_ac():
    from readiness import epic_qa_checklist

    epic = {"identifier": "EPIC-1", "description": "No epic AC"}
    children = [
        {"identifier": "C-1", "state": "Done", "description": "## Acceptance Criteria\n\n- AC1"},
    ]
    result = epic_qa_checklist(epic, children)
    assert result["ready"] is False
    assert not any(item["key"] == "epic_ac" and item["passed"] for item in result["items"])


def test_epic_qa_checklist_no_children():
    from readiness import epic_qa_checklist

    epic = {"identifier": "EPIC-1", "description": "## Acceptance Criteria\n\n- Epic AC"}
    result = epic_qa_checklist(epic, [])
    assert result["ready"] is False
    assert result["total_children"] == 0
    assert result["done_children"] == 0
