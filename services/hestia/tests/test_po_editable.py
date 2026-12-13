"""Tests for COM-189: read-only enforcement on Done/Cancelled stories."""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from athena_client import UpstreamError
from po import _ensure_editable, cancel_story, pick_story, set_priority


def test_ensure_editable_raises_when_done():
    with patch(
        "po.get_issue",
        new=AsyncMock(
            return_value={"identifier": "COM-1", "title": "X", "state": "Done"}
        ),
    ):
        with pytest.raises(UpstreamError):
            asyncio.run(_ensure_editable("COM-1"))


def test_ensure_editable_raises_when_canceled():
    with patch(
        "po.get_issue",
        new=AsyncMock(
            return_value={"identifier": "COM-1", "title": "X", "state": "Canceled"}
        ),
    ):
        with pytest.raises(UpstreamError):
            asyncio.run(_ensure_editable("COM-1"))


def test_ensure_editable_passes_when_active():
    with patch(
        "po.get_issue",
        new=AsyncMock(
            return_value={"identifier": "COM-1", "title": "X", "state": "Todo"}
        ),
    ) as g:
        story = asyncio.run(_ensure_editable("COM-1"))
    assert story["state"] == "Todo"
    g.assert_awaited_once_with("COM-1")


def test_pick_story_rejects_done():
    with patch(
        "po.get_issue",
        new=AsyncMock(
            return_value={"identifier": "COM-1", "title": "X", "state": "Done"}
        ),
    ), patch("po.update_state", new=AsyncMock()) as upd:
        with pytest.raises(UpstreamError):
            asyncio.run(pick_story("COM-1"))
    upd.assert_not_awaited()


def test_cancel_story_rejects_canceled():
    with patch(
        "po.get_issue",
        new=AsyncMock(
            return_value={"identifier": "COM-1", "title": "X", "state": "Canceled"}
        ),
    ), patch("po.update_state", new=AsyncMock()) as upd:
        with pytest.raises(UpstreamError):
            asyncio.run(cancel_story("COM-1"))
    upd.assert_not_awaited()


def test_set_priority_rejects_done():
    with patch(
        "po.get_issue",
        new=AsyncMock(
            return_value={"identifier": "COM-1", "title": "X", "state": "Done"}
        ),
    ), patch("po.update_priority", new=AsyncMock()) as upd:
        with pytest.raises(UpstreamError):
            asyncio.run(set_priority("COM-1", 2))
    upd.assert_not_awaited()


def test_pick_story_allows_active():
    with patch(
        "po.get_issue",
        new=AsyncMock(
            return_value={"identifier": "COM-1", "title": "X", "state": "Backlog"}
        ),
    ), patch(
        "po.update_state",
        new=AsyncMock(return_value={"identifier": "COM-1", "state": "Ready"}),
    ) as upd:
        result = asyncio.run(pick_story("COM-1"))
    assert result["state"] == "Ready"
    upd.assert_awaited_once_with("COM-1", "Ready")
