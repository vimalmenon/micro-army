"""Tests for script_writer generation functions."""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from athena_client import UpstreamError
from script_writer import (
    _audience_guidance,
    _focus_line,
    _research_context,
    _steps_context,
    generate_enhancement,
    generate_metadata,
    generate_outline,
    generate_revision,
    generate_script_text,
    suggest_topics,
)

SOURCES = [
    {"title": "A", "url": "https://a", "content": "content a"},
    {"title": "B", "url": "https://b", "content": "content b"},
]


class TestHelpers:
    def test_research_context_numbers(self):
        ctx = _research_context(SOURCES)
        assert "[1] A (https://a)" in ctx
        assert "[2] B (https://b)" in ctx

    def test_focus_line_lists_points(self):
        assert "cost" in _focus_line(["cost", "security"])

    def test_steps_context_marks_research_only(self):
        ctx = _steps_context(
            [
                {
                    "name": "Research",
                    "purpose": "find sources",
                    "outputs": ["sources"],
                    "research_only": True,
                }
            ]
        )
        assert "Research" in ctx
        assert "research-only" in ctx
        assert (
            "Research-only steps gather inputs and must NOT be narrated as script sections."
            in ctx
        )
        assert _steps_context([]) == ""

    def test_focus_line_balanced(self):
        assert "balanced" in _focus_line([])


class TestGenerateOutline:
    def test_parses_array(self):
        with patch("script_writer.generate_text", new=AsyncMock(return_value='[{"title": "S"}]')):
            result = asyncio.run(generate_outline("t", ["f"], SOURCES))
        assert result == [{"title": "S"}]

    def test_malformed_raises(self):
        with patch("script_writer.generate_text", new=AsyncMock(return_value="not json")):
            with pytest.raises(UpstreamError):
                asyncio.run(generate_outline("t", [], SOURCES))

    def test_includes_workflow_steps(self):
        steps = [{"name": "Write", "purpose": "", "outputs": [], "research_only": False}]
        with patch(
            "script_writer.generate_text", new=AsyncMock(return_value='[{"title":"S"}]')
        ) as gen:
            result = asyncio.run(generate_outline("t", [], SOURCES, steps=steps))
        assert result == [{"title": "S"}]
        prompt = gen.call_args[0][0]
        assert "Workflow steps:" in prompt
        assert "Write" in prompt
        assert (
            "Research-only steps gather inputs and must NOT be narrated as script sections."
            in prompt
        )


class TestGenerateScriptText:
    def test_returns_text(self):
        with patch("script_writer.generate_text", new=AsyncMock(return_value="the script")):
            result = asyncio.run(generate_script_text("t", ["f"], [{"title": "S"}], SOURCES))
        assert result == "the script"

    def test_includes_workflow_steps(self):
        steps = [{"name": "Write", "purpose": "", "outputs": [], "research_only": False}]
        with patch(
            "script_writer.generate_text", new=AsyncMock(return_value="the script")
        ) as gen:
            result = asyncio.run(
                generate_script_text("t", [], [{"title": "S"}], SOURCES, steps=steps)
            )
        assert result == "the script"
        assert "Workflow steps:" in gen.call_args[0][0]


class TestGenerateMetadata:
    def test_parses_object(self):
        with patch(
            "script_writer.generate_text", new=AsyncMock(return_value='{"titles": ["a", "b"]}')
        ):
            result = asyncio.run(generate_metadata("t", [{"title": "S"}], SOURCES))
        assert result["titles"] == ["a", "b"]

    def test_malformed_raises(self):
        with patch("script_writer.generate_text", new=AsyncMock(return_value="not json")):
            with pytest.raises(UpstreamError):
                asyncio.run(generate_metadata("t", [], SOURCES))


class TestGenerateRevision:
    def test_returns_text_and_includes_keep(self):
        with patch("script_writer.generate_text", new=AsyncMock(return_value="revised")) as m:
            result = asyncio.run(
                generate_revision("t", "old", [{"title": "S"}], "narrow", [], ["S"], SOURCES)
            )
        assert result == "revised"
        assert "S" in m.call_args[0][0]

    def test_no_keep_marks_none(self):
        with patch("script_writer.generate_text", new=AsyncMock(return_value="revised")) as m:
            asyncio.run(generate_revision("t", "old", [], "", [], [], SOURCES))
        assert "none" in m.call_args[0][0]


class TestGenerateEnhancement:
    def test_returns_text(self):
        with patch("script_writer.generate_text", new=AsyncMock(return_value="better")):
            result = asyncio.run(generate_enhancement("t", "old", [], "", SOURCES))
        assert result == "better"


class TestSuggestTopics:
    def test_parses_array(self):
        with patch(
            "script_writer.generate_text",
            new=AsyncMock(return_value='["a", "b", "c", "d", "e"]'),
        ):
            result = asyncio.run(suggest_topics("niche"))
        assert result == ["a", "b", "c", "d", "e"]

    def test_malformed_raises(self):
        with patch("script_writer.generate_text", new=AsyncMock(return_value="not json")):
            with pytest.raises(UpstreamError):
                asyncio.run(suggest_topics("niche"))


class TestAudienceGuidance:
    def test_product_managers_gets_pm_specific_guidance(self):
        guidance = _audience_guidance("product managers")
        assert "value proposition" in guidance
        assert "product strategy" in guidance

    def test_unknown_audience_falls_back_to_generic(self):
        assert _audience_guidance("general") == "Write for a general audience."
