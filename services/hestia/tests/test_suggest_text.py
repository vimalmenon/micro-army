"""Tests for the generic suggest_text capability."""

import asyncio

from unittest.mock import AsyncMock, patch

from po import suggest_text


def test_suggest_text_parses_json_array():
    with patch(
        "po.generate_text",
        new=AsyncMock(return_value='["Add dark mode", "Add PWA install"]'),
    ):
        assert asyncio.run(suggest_text("add ")) == ["Add dark mode", "Add PWA install"]


def test_suggest_text_malformed_returns_empty():
    with patch("po.generate_text", new=AsyncMock(return_value="not json")):
        assert asyncio.run(suggest_text("x")) == []


def test_suggest_text_filters_non_strings_and_caps():
    with patch(
        "po.generate_text",
        new=AsyncMock(return_value='["a", 42, "  ", "b", "c", "d", "e", "f"]'),
    ):
        assert asyncio.run(suggest_text("x")) == ["a", "b", "c", "d", "e"]


def test_suggest_text_strips_code_fence():
    with patch(
        "po.generate_text",
        new=AsyncMock(return_value='```json\n["one", "two"]\n```'),
    ):
        assert asyncio.run(suggest_text("x")) == ["one", "two"]
