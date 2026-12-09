"""Tests for blog_pipeline.py (phased advance + revise/enhance)."""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from athena_client import UpstreamError
from blog_pipeline import advance, enhance, revise


def _item(phase="idea", **kw):
    base = {
        "id": "abc",
        "kind": "blog",
        "phase": phase,
        "topic": "Topic",
        "angle": "angle",
        "audience": "general",
        "tone": "professional",
        "length": "800-1200 words",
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
        merged = {**_item(phase), **fields, **extra}
        return merged

    return _u


class TestAdvance:
    def test_idea_runs_research(self):
        with (
            patch("blog_pipeline.search", new=AsyncMock(return_value=[])),
            patch("blog_pipeline.research_brief", new=AsyncMock(return_value={"key_facts": "f"})),
            patch("blog_pipeline.update_item", new=AsyncMock(side_effect=_updater("research"))),
        ):
            result = asyncio.run(advance(_item("idea")))
        assert result["phase"] == "research"

    def test_outline_runs_draft(self):
        with (
            patch("blog_pipeline.generate_blog_post", new=AsyncMock(return_value="draft")),
            patch("blog_pipeline.update_item", new=AsyncMock(side_effect=_updater("draft", draft="draft"))),
        ):
            result = asyncio.run(advance(_item("outline", outline=[{"title": "S"}])))
        assert result["phase"] == "draft"
        assert result["draft"] == "draft"

    def test_outline_uses_default_length_when_unset(self):
        with (
            patch("blog_pipeline.generate_blog_post", new=AsyncMock(return_value="draft")) as gen,
            patch("blog_pipeline.update_item", new=AsyncMock(side_effect=_updater("draft", draft="draft"))),
        ):
            asyncio.run(advance(_item("outline", outline=[{"title": "S"}], length="")))
        assert gen.call_args.kwargs["length"] == "800-1200 words"

    def test_revise_runs_metadata(self):
        with (
            patch("blog_pipeline.generate_blog_metadata", new=AsyncMock(return_value={"title": "T"})),
            patch("blog_pipeline.update_item", new=AsyncMock(side_effect=_updater("ready", metadata={"title": "T"}))),
        ):
            result = asyncio.run(advance(_item("revise")))
        assert result["phase"] == "ready"

    def test_done_raises(self):
        with pytest.raises(UpstreamError):
            asyncio.run(advance(_item("done")))


class TestRevise:
    def test_revises_draft(self):
        with (
            patch("blog_pipeline.generate_blog_revision", new=AsyncMock(return_value="new")),
            patch("blog_pipeline.update_item", new=AsyncMock(side_effect=_updater("revise", draft="new"))),
        ):
            result = asyncio.run(revise(_item("revise", draft="old"), "scope", []))
        assert result["draft"] == "new"


class TestEnhance:
    def test_enhances_draft(self):
        with (
            patch("blog_pipeline.generate_blog_enhancement", new=AsyncMock(return_value="better")),
            patch("blog_pipeline.update_item", new=AsyncMock(side_effect=_updater("revise", draft="better"))),
        ):
            result = asyncio.run(enhance(_item("revise", draft="old"), "polish"))
        assert result["draft"] == "better"
