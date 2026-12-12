import asyncio
from unittest.mock import AsyncMock, patch

from code_analysis import (
    _keywords,
    _parse_analysis,
    analyze_story,
    get_analysis,
    list_analyses,
)


def test_keywords_strips_stopwords_and_short_tokens():
    keywords = _keywords("Add a new code-analysis agent so the PO can focus")

    assert "add" in keywords
    assert "code-analysis" in keywords
    assert "agent" in keywords
    assert "the" not in keywords
    assert "so" not in keywords
    assert "can" not in keywords


def test_parse_analysis_strips_json_fences():
    raw = (
        '```json\n{"affected_files": ["app.py"], '
        '"risk": "low", "effort": "S", "notes": "small"}\n```'
    )

    assert _parse_analysis(raw) == {
        "affected_files": ["app.py"],
        "risk": "low",
        "effort": "S",
        "notes": "small",
    }


def test_parse_analysis_defaults_on_non_json():
    raw = "not json"

    assert _parse_analysis(raw) == {
        "affected_files": [],
        "risk": "medium",
        "effort": "M",
        "notes": raw,
    }


def test_analyze_story_without_repo_marks_code_uninspected():
    with patch(
        "code_analysis.linear_client.get_issue",
        new=AsyncMock(
            return_value={
                "identifier": "COM-1",
                "title": "Fix login",
                "description": "login broken",
            }
        ),
    ), patch(
        "code_analysis.pythia_client.generate_text",
        new=AsyncMock(
            return_value=(
                '{"affected_files": ["auth.py"], "risk": "high", '
                '"effort": "M", "notes": "review"}'
            )
        ),
    ), patch("code_analysis.put_item", new=AsyncMock()), patch(
        "code_analysis._append_knowledge", new=AsyncMock()
    ) as append_knowledge:
        result = asyncio.run(analyze_story("COM-1"))

    assert result["identifier"] == "COM-1"
    assert result["risk"] == "high"
    assert result["affected_files"] == ["auth.py"]
    assert result["code_inspected"] is False
    append_knowledge.assert_awaited_once()


def test_analyze_story_with_repo_context_marks_code_inspected():
    with patch(
        "code_analysis.linear_client.get_issue",
        new=AsyncMock(
            return_value={"title": "Fix login", "description": "login broken"}
        ),
    ), patch(
        "code_analysis.pythia_client.generate_text",
        new=AsyncMock(
            return_value=(
                '{"affected_files": [], "risk": "medium", '
                '"effort": "M", "notes": "ok"}'
            )
        ),
    ), patch("code_analysis.put_item", new=AsyncMock()), patch(
        "code_analysis._append_knowledge", new=AsyncMock()
    ):
        result = asyncio.run(
            analyze_story("COM-1", repo_context="a.py: def login()")
        )

    assert result["code_inspected"] is True


def test_get_analysis_returns_stored_dict():
    stored = {"identifier": "COM-1", "risk": "low"}

    with patch(
        "code_analysis.get_item",
        new=AsyncMock(return_value={"analysis": stored}),
    ):
        assert asyncio.run(get_analysis("COM-1")) == stored


def test_get_analysis_returns_none_when_missing():
    with patch("code_analysis.get_item", new=AsyncMock(return_value=None)):
        assert asyncio.run(get_analysis("COM-1")) is None


def test_list_analyses_maps_stored_items():
    with patch(
        "code_analysis.query_items",
        new=AsyncMock(
            return_value=[
                {"id": "COM-1", "analysis": {"risk": "low"}},
                {"id": "COM-2", "analysis": {"risk": "high"}},
            ]
        ),
    ):
        assert asyncio.run(list_analyses()) == [
            {"identifier": "COM-1", "risk": "low"},
            {"identifier": "COM-2", "risk": "high"},
        ]
