"""Tests for the product-owner roadmap builder."""

import asyncio

from unittest.mock import AsyncMock, patch

from po import _render_roadmap_markdown, build_roadmap, sync_roadmap


def _backlog() -> list[dict]:
    return [
        # epics
        {"identifier": "COM-122", "title": "Epic 1 — Observability", "parent": None, "priority": None, "state": None},
        {"identifier": "COM-123", "title": "Epic 2 — Sophia 2.0", "parent": None, "priority": None, "state": None},
        # stories under COM-122 (sorted by priority, then identifier)
        {"identifier": "COM-129", "title": "S1.3 metrics", "parent": "COM-122", "priority": 3, "state": "Done"},
        {"identifier": "COM-127", "title": "S1.1 health", "parent": "COM-122", "priority": 2, "state": "Done"},
        {"identifier": "COM-128", "title": "S1.2 logs", "parent": "COM-122", "priority": 2, "state": "Done"},
        # story under COM-123
        {"identifier": "COM-131", "title": "S2.1 chat", "parent": "COM-123", "priority": 2, "state": "Done"},
        # orphan (no parent, not referenced as an epic)
        {"identifier": "COM-21", "title": "Qwen TTS", "parent": None, "priority": 1, "state": "Todo"},
    ]


def test_build_roadmap_groups_by_epic_and_sorts():
    with patch("po.get_backlog", new=AsyncMock(return_value=_backlog())):
        result = asyncio.run(build_roadmap())
    assert [e["identifier"] for e in result["epics"]] == ["COM-122", "COM-123"]
    epics = {e["identifier"]: e for e in result["epics"]}
    assert [s["identifier"] for s in epics["COM-122"]["stories"]] == ["COM-127", "COM-128", "COM-129"]
    assert [s["identifier"] for s in epics["COM-123"]["stories"]] == ["COM-131"]
    assert [s["identifier"] for s in result["orphans"]] == ["COM-21"]


def test_render_roadmap_markdown():
    roadmap = {
        "epics": [
            {
                "identifier": "COM-122",
                "title": "Epic 1",
                "stories": [
                    {"identifier": "COM-127", "title": "health", "priority": 2, "state": "Done"},
                ],
            },
        ],
        "orphans": [],
    }
    md = _render_roadmap_markdown(roadmap)
    assert "# Product Roadmap" in md
    assert "## Epic 1 (COM-122)" in md
    assert "- [High] COM-127 — health (Done)" in md


def test_sync_roadmap_writes_wiki():
    with patch("po.get_backlog", new=AsyncMock(return_value=_backlog())), \
         patch("po.put_wiki_article", new=AsyncMock(return_value={})) as put:
        asyncio.run(sync_roadmap())
    put.assert_awaited_once()
    assert put.await_args is not None
    args = put.await_args[0]
    assert args[0] == "product-roadmap"
    assert args[1] == "Product Roadmap"
    assert "Epic 1 — Observability (COM-122)" in args[2]
