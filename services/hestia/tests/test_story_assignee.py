import asyncio
from unittest.mock import AsyncMock, patch

from po import _auto_assign_story, pick_story


def test_auto_assign_story_assigns_when_unassigned():
    with (
        patch(
            "po.get_issue",
            new=AsyncMock(return_value={"identifier": "COM-1", "assignee": None}),
        ),
        patch(
            "po.find_user_by_email",
            new=AsyncMock(
                return_value={
                    "id": "u1",
                    "name": "Vimal",
                    "email": "vimal.webs@gmail.com",
                }
            ),
        ),
        patch("po.update_assignee", new=AsyncMock()) as update_assignee,
        patch(
            "po.settings.story_default_assignee_email",
            "vimal.webs@gmail.com",
        ),
    ):
        asyncio.run(_auto_assign_story("COM-1", None))

    update_assignee.assert_awaited_once_with("COM-1", "u1")


def test_auto_assign_story_skips_when_assigned():
    with (
        patch(
            "po.get_issue",
            new=AsyncMock(return_value={"identifier": "COM-1", "assignee": "Someone"}),
        ),
        patch("po.find_user_by_email", new=AsyncMock()) as find_user_by_email,
        patch("po.update_assignee", new=AsyncMock()) as update_assignee,
    ):
        asyncio.run(_auto_assign_story("COM-1", None))

    find_user_by_email.assert_not_awaited()
    update_assignee.assert_not_awaited()


def test_auto_assign_story_prefers_provided_email():
    with (
        patch("po.get_issue", new=AsyncMock(return_value={"assignee": None})),
        patch(
            "po.find_user_by_email",
            new=AsyncMock(return_value={"id": "u2"}),
        ) as find_user_by_email,
        patch("po.update_assignee", new=AsyncMock()),
    ):
        asyncio.run(_auto_assign_story("COM-1", "admin@example.com"))

    find_user_by_email.assert_awaited_once_with("admin@example.com")


def test_auto_assign_story_fail_soft():
    with (
        patch(
            "po.get_issue",
            new=AsyncMock(side_effect=Exception("boom")),
        ),
        patch("po.find_user_by_email", new=AsyncMock()),
        patch("po.update_assignee", new=AsyncMock()) as update_assignee,
    ):
        asyncio.run(_auto_assign_story("COM-1", None))

    update_assignee.assert_not_awaited()


def test_pick_story_triggers_auto_assign():
    with (
        patch("po._ensure_editable", new=AsyncMock(return_value={"state": "Backlog"})),
        patch("po._require_ready", new=AsyncMock()),
        patch("po.update_state", new=AsyncMock()),
        patch("po._record_story_dates", new=AsyncMock()),
        patch("po._auto_assign_story", new=AsyncMock()) as auto_assign_story,
        patch("po._audit", new=AsyncMock()),
    ):
        result = asyncio.run(pick_story("COM-1", assignee_email="a@b.com"))

    auto_assign_story.assert_awaited_once_with("COM-1", "a@b.com")
    assert result == {"identifier": "COM-1", "state": "Ready"}
