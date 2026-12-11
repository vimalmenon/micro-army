import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

from design_suggest import generate_suggestions


def _run(coro):
    return asyncio.run(coro)


def test_no_image_returns_warning():
    with patch("design_suggest.get_article", new=AsyncMock(return_value={"content": "S"})), patch(
        "design_suggest.get_screenshot", new=AsyncMock(return_value={"id": "x", "url": None})
    ):
        result = _run(generate_suggestions("x"))
    assert result["suggestions"] == []
    assert any("no image" in w for w in result["warnings"])


def _mock_image():
    fake_image = MagicMock()
    fake_image.content = b"fakebytes"
    return fake_image


def test_parses_suggestions():
    raw_json = '[{"title":"T","description":"D","severity":"high","component":"C","standard":"S"}]'
    with patch("design_suggest.get_article", new=AsyncMock(return_value={"content": "S"})), patch(
        "design_suggest.get_screenshot",
        new=AsyncMock(
            return_value={"id": "x", "url": "http://a/bytes", "website": "admin", "scene": "s", "viewport": "desktop"}
        ),
    ), patch("design_suggest.httpx.AsyncClient") as mc, patch(
        "design_suggest.analyze_image", new=AsyncMock(return_value=raw_json)
    ):
        mc.return_value.__aenter__.return_value.get = AsyncMock(return_value=_mock_image())
        result = _run(generate_suggestions("x"))
    assert len(result["suggestions"]) == 1
    assert result["suggestions"][0]["title"] == "T"
    assert result["suggestions"][0]["severity"] == "high"


def test_bad_json_returns_warning():
    with patch("design_suggest.get_article", new=AsyncMock(return_value={"content": "S"})), patch(
        "design_suggest.get_screenshot", new=AsyncMock(return_value={"id": "x", "url": "http://a/bytes"})
    ), patch("design_suggest.httpx.AsyncClient") as mc, patch(
        "design_suggest.analyze_image", new=AsyncMock(return_value="not json at all")
    ):
        mc.return_value.__aenter__.return_value.get = AsyncMock(return_value=_mock_image())
        result = _run(generate_suggestions("x"))
    assert result["suggestions"] == []
    assert any("could not parse" in w for w in result["warnings"])


def test_prompt_includes_shared_component_library():
    captured = []
    with patch(
        "design_suggest.get_article",
        new=AsyncMock(return_value={"content": "Design standards article body"}),
    ), patch(
        "design_suggest.get_screenshot",
        new=AsyncMock(
            return_value={
                "id": "x",
                "url": "http://a/bytes",
                "website": "admin",
                "scene": "s",
                "viewport": "desktop",
            }
        ),
    ), patch("design_suggest.httpx.AsyncClient") as mc, patch(
        "design_suggest.analyze_image",
        new=AsyncMock(
            side_effect=lambda data_url, prompt: captured.append(prompt)
            or '[{"title":"T","description":"D","severity":"high","component":"StoryRow","standard":"S"}]'
        ),
    ):
        mc.return_value.__aenter__.return_value.get = AsyncMock(return_value=_mock_image())
        _run(generate_suggestions("x"))
    assert "Shared component library" in captured[0]
    assert "StoryRow" in captured[0]
    assert "SuggestionTextarea" in captured[0]
    assert "DataTable" in captured[0]
    assert "must be one of the shared components" in captured[0]
