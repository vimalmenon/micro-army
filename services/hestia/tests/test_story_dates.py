"""Tests for story start and completion date tracking."""

import asyncio
from unittest.mock import AsyncMock, patch

from athena_client import UpstreamError
from po import _record_story_dates, complete_story, pick_story


def test_complete_story_records_completion_date():
    with (
        patch(
            "po.get_issue",
            new=AsyncMock(return_value={"title": "T", "state": "In Review"}),
        ) as get_issue,
        patch("po.get_story_specs", new=AsyncMock(return_value={"qa_verdict": "pass"})),
        patch("po.update_state", new=AsyncMock()) as update_state,
        patch("po._record_story_dates", new=AsyncMock()) as record_dates,
        patch("po._audit", new=AsyncMock()) as audit,
    ):
        result = asyncio.run(complete_story("COM-1"))

    assert result == {"identifier": "COM-1", "state": "Done"}
    get_issue.assert_awaited_once_with("COM-1")
    update_state.assert_awaited_once_with("COM-1", "Done")
    assert record_dates.call_args.args == ("COM-1",)
    assert record_dates.call_args.kwargs["completed_at"]
    assert record_dates.call_args.kwargs["start_if_missing"] is True
    audit.assert_awaited_once_with("story_complete", "COM-1")


def test_pick_story_moves_to_ready_and_does_not_record_date():
    with (
        patch("po._ensure_editable", new=AsyncMock()),
        patch("po.update_state", new=AsyncMock()) as update_state,
        patch("po._record_story_dates", new=AsyncMock()) as record_dates,
        patch("po._audit", new=AsyncMock()),
    ):
        result = asyncio.run(pick_story("COM-1"))

    assert result == {"identifier": "COM-1", "state": "Ready"}
    update_state.assert_awaited_once_with("COM-1", "Ready")
    record_dates.assert_not_awaited()


def test_record_story_dates_preserves_existing_specs():
    with (
        patch(
            "po.get_item",
            new=AsyncMock(
                return_value={
                    "app": "po",
                    "id": "specs:COM-1",
                    "acceptance_criteria": "AC",
                    "started_at": "old",
                }
            ),
        ),
        patch("po.put_item", new=AsyncMock()) as put_item,
    ):
        asyncio.run(
            _record_story_dates("COM-1", completed_at="new", start_if_missing=True)
        )

    args, kwargs = put_item.call_args
    assert args == ("po", "specs:COM-1")
    assert kwargs == {
        "acceptance_criteria": "AC",
        "started_at": "old",
        "completed_at": "new",
    }


def test_record_story_dates_swallows_upstream_errors():
    with patch("po.get_item", new=AsyncMock(side_effect=UpstreamError("boom"))):
        result = asyncio.run(_record_story_dates("COM-1", completed_at="new"))

    assert result is None
