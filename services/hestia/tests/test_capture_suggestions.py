import asyncio
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, Mock

import capture_suggestions as captures
import httpx
import pytest
from athena_client import UpstreamError

SUGGESTION = {
    "title": "T",
    "description": "D",
    "severity": "high",
    "component": "Card",
    "standard": "Hierarchy",
}


@pytest.fixture
def clio(monkeypatch):
    items = {}

    async def post(url, *, json, headers):
        items[json["id"]] = json
        return httpx.Response(200)

    async def get(url, *, params, headers):
        item = items.get(params["id"])
        if item is None:
            return httpx.Response(404)
        return httpx.Response(200, json={"item": item})

    client = MagicMock()
    client.__aenter__.return_value = client
    client.post = AsyncMock(side_effect=post)
    client.get = AsyncMock(side_effect=get)
    factory = Mock(return_value=client)
    monkeypatch.setattr(captures.httpx, "AsyncClient", factory)
    monkeypatch.setattr(
        captures, "correlation_headers", lambda: {"x-correlation-id": "t"}
    )
    monkeypatch.setattr(captures.settings, "clio_svc_url", "http://clio/")
    monkeypatch.setattr(
        captures.settings, "dashscope_vision_model", "test-vision-model"
    )
    return items, client, factory


def test_generates_persists_and_retrieves(clio, monkeypatch):
    items, client, factory = clio
    generate = AsyncMock(
        return_value={
            "screenshot_id": "shot1",
            "standards_article": "design-standards",
            "suggestions": [SUGGESTION],
            "warnings": [],
        }
    )
    monkeypatch.setattr(captures, "generate_suggestions", generate)
    result = asyncio.run(captures.generate_capture_suggestions(" shot1 "))
    generate.assert_awaited_once_with("shot1")
    assert result == {
        "screenshot_id": "shot1",
        "status": "done",
        "suggestions": [SUGGESTION],
        "error": None,
        "warnings": [],
        "standards_article": "design-standards",
        "persisted": True,
        "persist_error": None,
    }
    item = items["shot1"]
    assert item["app"] == "screenshot-suggestions"
    assert item["id"] == item["screenshot_id"] == "shot1"
    assert item["suggestion_count"] == 1
    assert item["model"] == "test-vision-model"
    assert item["generated_at"] == item["created_at"] == item["updated_at"]
    assert datetime.fromisoformat(item["generated_at"]).utcoffset().total_seconds() == 0
    factory.assert_called_once_with(timeout=10.0)
    client.post.assert_awaited_once_with(
        "http://clio/vimal/item", json=item, headers={"x-correlation-id": "t"}
    )

    retrieved = asyncio.run(captures.get_capture_suggestions(" shot1 "))
    assert retrieved == {k: v for k, v in item.items() if k != "app"}
    assert retrieved["suggestions"] == [SUGGESTION]
    client.get.assert_awaited_once_with(
        "http://clio/vimal/item/screenshot-suggestions",
        params={"id": "shot1"},
        headers={"x-correlation-id": "t"},
    )


@pytest.mark.parametrize("configured", ["", None])
def test_persists_default_model_when_unset(clio, monkeypatch, configured):
    items, _, _ = clio
    monkeypatch.setattr(captures.settings, "dashscope_vision_model", configured)
    generator = AsyncMock(return_value={"suggestions": [SUGGESTION]})
    asyncio.run(captures.generate_capture_suggestions("shot1", generator=generator))
    assert items["shot1"]["model"] == "qwen3-vl-plus"


@pytest.mark.parametrize(
    ("warning", "error"),
    [
        ("could not fetch design standards: offline", None),
        (
            "vision analysis failed: dashscope returned 500",
            "vision analysis failed: dashscope returned 500",
        ),
        ("could not parse vision response: xx", "could not parse vision response: xx"),
    ],
)
def test_empty_suggestions_record_outcome(clio, warning, error):
    items, _, _ = clio
    generator = AsyncMock(return_value={"suggestions": [], "warnings": [warning]})
    result = asyncio.run(
        captures.generate_capture_suggestions("shot1", generator=generator)
    )
    assert result["persisted"] is True
    assert (
        result["status"] == items["shot1"]["status"] == ("failed" if error else "done")
    )
    assert result["error"] == items["shot1"]["error"] == error
    assert result["warnings"] == items["shot1"]["warnings"] == [warning]
    assert result["suggestions"] == items["shot1"]["suggestions"] == []


def test_generator_raises_records_error(clio):
    items, _, _ = clio
    generator = AsyncMock(side_effect=RuntimeError("vision down"))
    result = asyncio.run(
        captures.generate_capture_suggestions("shot1", generator=generator)
    )
    assert result["persisted"] is True
    assert result["status"] == items["shot1"]["status"] == "failed"
    assert result["error"] == items["shot1"]["error"] == "vision down"


@pytest.mark.parametrize(
    ("failure", "error"),
    [
        (
            httpx.Response(503, text="boom"),
            "clio put screenshot suggestions returned 503: boom",
        ),
        (RuntimeError("clio down"), "clio down"),
    ],
)
def test_persistence_failure_fails_soft(clio, caplog, failure, error):
    _, client, _ = clio
    client.post.side_effect = [failure]
    generator = AsyncMock(return_value={"suggestions": [SUGGESTION]})
    result = asyncio.run(
        captures.generate_capture_suggestions("shot1", generator=generator)
    )
    assert result["persisted"] is False
    assert result["persist_error"] == error
    assert result["status"] == "done"
    assert result["suggestions"] == [SUGGESTION]
    assert error in caplog.text
    assert asyncio.run(captures.get_capture_suggestions("shot1")) is None


def test_blank_id_skips_http(clio):
    _, _, factory = clio
    generator = AsyncMock()
    with pytest.raises(ValueError, match="screenshot_id is required"):
        asyncio.run(captures.generate_capture_suggestions(" ", generator=generator))
    assert asyncio.run(captures.get_capture_suggestions(" ")) is None
    generator.assert_not_awaited()
    factory.assert_not_called()


def test_get_not_found_returns_none(clio):
    assert asyncio.run(captures.get_capture_suggestions("missing")) is None


@pytest.mark.parametrize(
    ("failure", "error"),
    [
        (httpx.Response(503), "returned 503"),
        (httpx.ConnectError("offline"), "failed: offline"),
    ],
)
def test_get_upstream_error(clio, failure, error):
    _, client, _ = clio
    client.get.side_effect = [failure]
    with pytest.raises(UpstreamError, match=error):
        asyncio.run(captures.get_capture_suggestions("shot1"))


def test_normalize_filters_invalid_and_defaults_severity():
    assert captures.normalize_suggestions(
        [None, "bad", {"severity": "low"}, {"description": 12, "severity": []}]
    ) == [
        {
            "title": "",
            "description": "12",
            "severity": "medium",
            "component": "",
            "standard": "",
        }
    ]


def test_fatal_error_ignores_nonfatal_and_returns_first_fatal():
    assert captures._fatal_error(["could not fetch design standards: offline"]) == ""
    assert (
        captures._fatal_error(
            [
                "other warning",
                "Could not fetch screenshot image: offline",
                "screenshot has no image",
            ]
        )
        == "Could not fetch screenshot image: offline"
    )
