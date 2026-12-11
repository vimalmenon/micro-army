"""Tests for the PO focus-area feature."""

import asyncio

from unittest.mock import AsyncMock, patch

from athena_client import UpstreamError
from po import _focus_line, get_focus, set_focus, suggest_focus


def test_focus_line():
    assert _focus_line("Backup hardening") == " The current focus area is: Backup hardening."
    assert _focus_line(None) == ""
    assert _focus_line("") == ""


def test_get_focus():
    with patch(
        "po.get_active_focus_area", new=AsyncMock(return_value=None)
    ), patch("po.get_item", new=AsyncMock(return_value={"focus": "Admin PWA"})) as g:
        assert asyncio.run(get_focus()) == "Admin PWA"
    g.assert_awaited_once_with("po", "focus:default")


def test_get_focus_per_user():
    with patch(
        "po.get_active_focus_area", new=AsyncMock(return_value=None)
    ), patch("po.get_item", new=AsyncMock(return_value={"focus": "Backup"})) as g:
        assert asyncio.run(get_focus("user-123")) == "Backup"
    g.assert_awaited_once_with("po", "focus:user-123")


def test_get_focus_unset():
    with patch(
        "po.get_active_focus_area", new=AsyncMock(return_value=None)
    ), patch("po.get_item", new=AsyncMock(return_value=None)):
        assert asyncio.run(get_focus()) is None


def test_set_focus():
    with patch("po.put_item", new=AsyncMock(return_value={})) as p, patch(
        "po.set_active_focus_area",
        new=AsyncMock(return_value={"focuses": ["Backup"], "active": "Backup"}),
    ):
        assert asyncio.run(set_focus("default", "Backup")) == {"focus": "Backup"}
    p.assert_awaited_once_with("po", "focus:default", focus="Backup")


def test_set_focus_per_user():
    with patch("po.put_item", new=AsyncMock(return_value={})) as p, patch(
        "po.set_active_focus_area",
        new=AsyncMock(return_value={"focuses": ["Backup"], "active": "Backup"}),
    ):
        assert asyncio.run(set_focus("user-123", "Backup")) == {"focus": "Backup"}
    p.assert_awaited_once_with("po", "focus:user-123", focus="Backup")


def test_suggest_focus_parses_json():
    with patch("po.get_backlog", new=AsyncMock(return_value=[])), \
         patch(
             "po.generate_text",
             new=AsyncMock(
                 return_value='{"focus": "Backup hardening", '
                 '"reasoning": "Three high-priority backup stories are stalled."}'
             ),
         ):
        result = asyncio.run(suggest_focus())
    assert result["focus"] == "Backup hardening"
    assert "backup" in result["reasoning"].lower()


def test_get_focus_prefers_active_focus_area():
    with patch(
        "po.get_active_focus_area", new=AsyncMock(return_value="Growth")
    ) as active, patch("po.get_item", new=AsyncMock()) as g:
        assert asyncio.run(get_focus()) == "Growth"
    active.assert_awaited_once()
    g.assert_not_awaited()


def test_set_focus_syncs_focus_area_store():
    with patch("po.put_item", new=AsyncMock(return_value={})), patch(
        "po.set_active_focus_area", new=AsyncMock(return_value={})
    ) as sync:
        assert asyncio.run(set_focus("default", "Backup")) == {"focus": "Backup"}
    sync.assert_awaited_once_with("Backup")


def test_set_focus_store_sync_failure_is_soft():
    with patch("po.put_item", new=AsyncMock(return_value={})), patch(
        "po.set_active_focus_area", new=AsyncMock(side_effect=UpstreamError("boom"))
    ):
        assert asyncio.run(set_focus("default", "Backup")) == {"focus": "Backup"}
