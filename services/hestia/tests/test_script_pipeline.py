"""Tests for script_pipeline.py (phased advance)."""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from athena_client import UpstreamError
from script_pipeline import advance, enhance, revise


def _item(phase="idea", **kw):
    base = {
        "id": "abc",
        "kind": "script",
        "phase": phase,
        "topic": "Topic",
        "angle": "angle",
        "audience": "general",
        "tone": "professional",
        "length": "8-10 minutes",
        "brief": None,
        "outline": [],
        "draft": None,
        "metadata": None,
        "sources": [],
    }
    base.update(kw)
    return base


def _updater(phase, **extra):
    async def _u(item_id, **fields):
        return {**_item(phase), **fields, **extra}

    return _u


class TestAdvance:
    def test_idea_runs_research(self):
        with (
            patch("script_pipeline.search", new=AsyncMock(return_value=[])),
            patch("script_pipeline.research_brief", new=AsyncMock(return_value={"key_facts": "f"})),
            patch("script_pipeline.update_item", new=AsyncMock(side_effect=_updater("research"))),
        ):
            result = asyncio.run(advance(_item("idea")))
        assert result["phase"] == "research"

    def test_research_runs_outline(self):
        with (
            patch("script_pipeline.generate_outline", new=AsyncMock(return_value=[{"title": "S"}])),
            patch("script_pipeline.update_item", new=AsyncMock(side_effect=_updater("outline", outline=[{"title": "S"}]))),
        ):
            result = asyncio.run(advance(_item("research", brief={"key_facts": "f"})))
        assert result["phase"] == "outline"

    def test_research_passes_workflow_steps(self):
        steps = [{"name": "Research", "purpose": "Find sources", "outputs": [], "research_only": True}]
        with (
            patch("script_pipeline.list_steps", new=AsyncMock(return_value=steps)),
            patch("script_pipeline.search", new=AsyncMock(return_value=[])),
            patch(
                "script_pipeline.research_brief",
                new=AsyncMock(return_value={"key_facts": "f"}),
            ),
            patch(
                "script_pipeline.update_item",
                new=AsyncMock(side_effect=_updater("outline", outline=[{"title": "S"}])),
            ),
            patch(
                "script_pipeline.generate_outline",
                new=AsyncMock(return_value=[{"title": "S"}]),
            ) as gen,
        ):
            asyncio.run(advance(_item("research", brief={"key_facts": "f"})))
        assert gen.call_args.kwargs["steps"] == steps

    def test_research_steps_failure_falls_back_to_empty(self):
        with (
            patch(
                "script_pipeline.list_steps",
                new=AsyncMock(side_effect=Exception("boom")),
            ),
            patch("script_pipeline.search", new=AsyncMock(return_value=[])),
            patch(
                "script_pipeline.research_brief",
                new=AsyncMock(return_value={"key_facts": "f"}),
            ),
            patch(
                "script_pipeline.update_item",
                new=AsyncMock(side_effect=_updater("outline", outline=[{"title": "S"}])),
            ),
            patch(
                "script_pipeline.generate_outline",
                new=AsyncMock(return_value=[{"title": "S"}]),
            ) as gen,
        ):
            result = asyncio.run(advance(_item("research", brief={"key_facts": "f"})))
        assert result["phase"] == "outline"
        assert gen.call_args.kwargs["steps"] == []

    def test_outline_runs_draft(self):
        with (
            patch("script_pipeline.generate_script_text", new=AsyncMock(return_value="draft")),
            patch("script_pipeline.update_item", new=AsyncMock(side_effect=_updater("draft", draft="draft"))),
        ):
            result = asyncio.run(advance(_item("outline", outline=[{"title": "S"}])))
        assert result["phase"] == "draft"

    def test_outline_passes_workflow_steps(self):
        steps = [{"name": "Write", "purpose": "Draft the script", "outputs": ["draft"]}]
        with (
            patch("script_pipeline.list_steps", new=AsyncMock(return_value=steps)),
            patch("script_pipeline.generate_script_text", new=AsyncMock(return_value="draft")) as gen,
            patch(
                "script_pipeline.update_item",
                new=AsyncMock(side_effect=_updater("draft", draft="draft")),
            ),
        ):
            asyncio.run(advance(_item("outline", outline=[{"title": "S"}])))
        assert gen.call_args.kwargs["steps"] == steps

    def test_outline_uses_default_length_when_unset(self):
        with (
            patch("script_pipeline.generate_script_text", new=AsyncMock(return_value="draft")) as gen,
            patch("script_pipeline.update_item", new=AsyncMock(side_effect=_updater("draft", draft="draft"))),
        ):
            asyncio.run(advance(_item("outline", outline=[{"title": "S"}], length="")))
        assert gen.call_args.kwargs["length"] == "8-10 minutes"

    def test_done_raises(self):
        with pytest.raises(UpstreamError):
            asyncio.run(advance(_item("done")))


class TestRevise:
    def test_revises_draft(self):
        with (
            patch("script_pipeline.generate_revision", new=AsyncMock(return_value="new")),
            patch("script_pipeline.update_item", new=AsyncMock(side_effect=_updater("revise", draft="new"))),
        ):
            result = asyncio.run(revise(_item("revise", draft="old"), "scope", []))
        assert result["draft"] == "new"


class TestEnhance:
    def test_enhances_draft(self):
        with (
            patch("script_pipeline.generate_enhancement", new=AsyncMock(return_value="better")),
            patch("script_pipeline.update_item", new=AsyncMock(side_effect=_updater("revise", draft="better"))),
        ):
            result = asyncio.run(enhance(_item("revise", draft="old"), "polish"))
        assert result["draft"] == "better"
