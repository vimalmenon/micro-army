"""Tests for blog post generation (blog_writer.py)."""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from athena_client import UpstreamError
from blog_writer import (
    generate_blog_enhancement,
    generate_blog_metadata,
    generate_blog_outline,
    generate_blog_post,
    generate_blog_revision,
    suggest_blog_topics,
)


def _sources():
    return [{"title": "S1", "url": "http://x", "content": "some research"}]


class TestOutline:
    def test_returns_sections(self):
        with patch(
            "blog_writer.generate_text",
            new=AsyncMock(return_value='[{"title":"Intro","summary":"s","focus_points":[],"weight":5}]'),
        ):
            outline = asyncio.run(generate_blog_outline("Topic", "scope", _sources()))
        assert outline[0]["title"] == "Intro"

    def test_parse_failure_raises(self):
        with patch("blog_writer.generate_text", new=AsyncMock(return_value="not json")):
            with pytest.raises(UpstreamError):
                asyncio.run(generate_blog_outline("Topic", "", _sources()))


class TestPost:
    def test_returns_markdown(self):
        with patch("blog_writer.generate_text", new=AsyncMock(return_value="## Intro\n...")):
            post = asyncio.run(generate_blog_post("Topic", "scope", [], _sources()))
        assert post == "## Intro\n..."


class TestMetadata:
    def test_returns_meta(self):
        with patch(
            "blog_writer.generate_text",
            new=AsyncMock(return_value='{"titles":["A"],"description":"d","tags":["x"],"slug":"a-b"}'),
        ):
            meta = asyncio.run(generate_blog_metadata("Topic", [], _sources()))
        assert meta["slug"] == "a-b"


class TestRevision:
    def test_preserves_kept_sections_directive(self):
        with patch("blog_writer.generate_text", new=AsyncMock(return_value="revised")) as gt:
            asyncio.run(generate_blog_revision("Topic", "post", [], "new scope", ["Intro"], _sources()))
        prompt = gt.call_args[0][0]
        assert "Preserve VERBATIM" in prompt
        assert "Intro" in prompt


class TestEnhancement:
    def test_returns_enhanced(self):
        with patch("blog_writer.generate_text", new=AsyncMock(return_value="better")):
            post = asyncio.run(generate_blog_enhancement("Topic", "post", [], "polish", _sources()))
        assert post == "better"


class TestTopics:
    def test_returns_topics(self):
        with patch("blog_writer.generate_text", new=AsyncMock(return_value='["a","b"]')):
            topics = asyncio.run(suggest_blog_topics("niche"))
        assert topics == ["a", "b"]
