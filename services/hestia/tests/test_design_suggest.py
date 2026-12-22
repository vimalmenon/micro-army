import asyncio
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from design_suggest import generate_suggestions
from vision_client import VisionError


@pytest.fixture(autouse=True)
def _stub_suggestion_dependencies(monkeypatch):
    monkeypatch.setattr(
        "design_suggest.inject_active_lessons",
        AsyncMock(side_effect=lambda _, prompt, **kwargs: prompt),
    )
    monkeypatch.setattr("issue_client.get_backlog", AsyncMock(return_value=[]))
    monkeypatch.setattr("po_status._scan_app", AsyncMock(return_value=[]))
    monkeypatch.setattr("po_status.put_item", AsyncMock())


def _run(coro):
    return asyncio.run(coro)


def test_no_image_returns_warning():
    with patch(
        "design_suggest.get_article", new=AsyncMock(return_value={"content": "S"})
    ), patch(
        "design_suggest.get_screenshot",
        new=AsyncMock(return_value={"id": "x", "url": None}),
    ):
        result = _run(generate_suggestions("x"))
    assert result["suggestions"] == []
    assert any("no image" in w for w in result["warnings"])


def _mock_image(status=200):
    return httpx.Response(
        status, content=b"fakebytes", request=httpx.Request("GET", "http://a/bytes")
    )


def test_parses_suggestions():
    raw_json = '[{"title":"T","description":"D","severity":"high","component":"C","standard":"S"}]'
    with patch(
        "design_suggest.get_article", new=AsyncMock(return_value={"content": "S"})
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
    ), patch(
        "design_suggest.httpx.AsyncClient"
    ) as mc, patch(
        "design_suggest.analyze_image", new=AsyncMock(return_value=raw_json)
    ):
        mc.return_value.__aenter__.return_value.get = AsyncMock(
            return_value=_mock_image()
        )
        result = _run(generate_suggestions("x"))
    assert len(result["suggestions"]) == 1
    assert result["suggestions"][0]["title"] == "T"
    assert result["suggestions"][0]["severity"] == "high"


def test_bad_json_returns_warning():
    with patch(
        "design_suggest.get_article", new=AsyncMock(return_value={"content": "S"})
    ), patch(
        "design_suggest.get_screenshot",
        new=AsyncMock(return_value={"id": "x", "url": "http://a/bytes"}),
    ), patch(
        "design_suggest.httpx.AsyncClient"
    ) as mc, patch(
        "design_suggest.analyze_image", new=AsyncMock(return_value="not json at all")
    ):
        mc.return_value.__aenter__.return_value.get = AsyncMock(
            return_value=_mock_image()
        )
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
    ), patch(
        "design_suggest.httpx.AsyncClient"
    ) as mc, patch(
        "design_suggest.analyze_image",
        new=AsyncMock(
            side_effect=lambda data_url, prompt: captured.append(prompt)
            or '[{"title":"T","description":"D","severity":"high","component":"StoryRow","standard":"S"}]'
        ),
    ):
        mc.return_value.__aenter__.return_value.get = AsyncMock(
            return_value=_mock_image()
        )
        _run(generate_suggestions("x"))
    assert "Shared component library" in captured[0]
    assert "StoryRow" in captured[0]
    assert "SuggestionTextarea" in captured[0]
    assert "DataTable" in captured[0]
    assert "must be one of the shared components" in captured[0]


@pytest.mark.parametrize(
    ("fetch_status", "fetch_error", "vision_error", "warning"),
    [
        (
            200,
            httpx.ConnectError("offline"),
            None,
            "could not fetch screenshot image: offline",
        ),
        (404, None, None, "could not fetch screenshot image: Client error '404"),
        (
            200,
            None,
            VisionError("dashscope returned malformed payload"),
            "vision analysis failed: dashscope returned malformed payload",
        ),
        (
            200,
            None,
            httpx.ReadTimeout("timed out"),
            "vision analysis failed: timed out",
        ),
    ],
)
def test_image_or_vision_failure_returns_partial_result(
    fetch_status, fetch_error, vision_error, warning, caplog
):
    with patch(
        "design_suggest.get_article", new=AsyncMock(return_value={"content": "S"})
    ), patch(
        "design_suggest.get_screenshot",
        new=AsyncMock(return_value={"url": "http://a/bytes"}),
    ), patch(
        "design_suggest.httpx.AsyncClient"
    ) as client, patch(
        "design_suggest.analyze_image", new=AsyncMock(side_effect=vision_error)
    ) as analyze:
        client.return_value.__aenter__.return_value.get = AsyncMock(
            return_value=_mock_image(fetch_status), side_effect=fetch_error
        )
        result = _run(generate_suggestions("x"))
    assert result["screenshot_id"] == "x"
    assert result["standards_article"] == "design-standards"
    assert result["suggestions"] == []
    assert len(result["warnings"]) == 1
    assert result["warnings"][0].startswith(warning)
    assert warning in caplog.text
    if fetch_error or fetch_status != 200:
        analyze.assert_not_awaited()
