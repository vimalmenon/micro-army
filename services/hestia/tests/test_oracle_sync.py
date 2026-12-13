"""Tests for oracle.sync_oracle_po (COM-825)."""

import asyncio
from unittest.mock import AsyncMock, patch

from oracle import sync_oracle_po


class TestSyncOraclePo:
    def test_sync_combines_digest_focus_scope(self):
        with (
            patch(
                "oracle.digest_po_updates",
                new=AsyncMock(return_value={"updated": True, "summary": "kb-updated"}),
            ),
            patch(
                "oracle.oracle_focus",
                new=AsyncMock(return_value={"focus": "  Focused on scope work  "}),
            ),
            patch(
                "oracle.get_scope_text",
                new=AsyncMock(return_value="scope text"),
            ),
        ):
            result = asyncio.run(sync_oracle_po())

        assert result["digest_updated"] is True
        assert result["digest_summary"] == "kb-updated"
        assert result["focus"] == "Focused on scope work"
        assert result["scope_text"] == "scope text"
        assert result["synced_at"]

    def test_sync_fail_soft_on_digest_error(self):
        with (
            patch(
                "oracle.digest_po_updates",
                new=AsyncMock(side_effect=RuntimeError("kb down")),
            ),
            patch("oracle.oracle_focus", new=AsyncMock(return_value={"focus": "f"})),
            patch("oracle.get_scope_text", new=AsyncMock(return_value="s")),
        ):
            result = asyncio.run(sync_oracle_po())

        assert result["digest_updated"] is False
        assert "knowledge refresh failed" in result["digest_summary"]
        assert result["focus"] == "f"

    def test_sync_fail_soft_on_focus_error(self):
        with (
            patch(
                "oracle.digest_po_updates",
                new=AsyncMock(return_value={"updated": False, "summary": ""}),
            ),
            patch(
                "oracle.oracle_focus",
                new=AsyncMock(side_effect=RuntimeError("llm down")),
            ),
            patch("oracle.get_scope_text", new=AsyncMock(return_value="s")),
        ):
            result = asyncio.run(sync_oracle_po())

        assert result["focus"] == ""
        assert result["scope_text"] == "s"

    def test_sync_fail_soft_on_scope_error(self):
        with (
            patch(
                "oracle.digest_po_updates",
                new=AsyncMock(return_value={"updated": False, "summary": ""}),
            ),
            patch("oracle.oracle_focus", new=AsyncMock(return_value={"focus": "f"})),
            patch(
                "oracle.get_scope_text",
                new=AsyncMock(side_effect=RuntimeError("scope err")),
            ),
        ):
            result = asyncio.run(sync_oracle_po())

        assert result["scope_text"] == ""
        assert result["focus"] == "f"
