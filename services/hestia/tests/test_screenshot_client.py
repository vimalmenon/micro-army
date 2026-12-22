import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from athena_client import UpstreamError
from config import settings
from screenshot_client import (
    add_screenshot,
    delete_screenshot,
    get_screenshot,
    get_screenshot_image,
    get_viewport_coverage,
    list_screenshots,
)


def test_get_viewport_coverage_quotes_profile_and_returns_report(monkeypatch):
    monkeypatch.setattr(settings, "argus_svc_url", "http://argus/")
    report = {"profile": "design/admin #1", "captured_cells": 1}
    resp = MagicMock(status_code=200)
    resp.json.return_value = report
    headers = {"X-Correlation-ID": "test"}
    with (
        patch("screenshot_client.httpx.AsyncClient") as mc,
        patch("screenshot_client.correlation_headers", return_value=headers),
    ):
        get = mc.return_value.__aenter__.return_value.get
        get.return_value = resp
        assert asyncio.run(get_viewport_coverage("design/admin #1")) == report

    mc.assert_called_once_with(timeout=30.0)
    get.assert_awaited_once_with(
        "http://argus/profiles/design%2Fadmin%20%231/coverage", headers=headers
    )


@pytest.mark.parametrize(
    ("status", "message"),
    [
        (404, "coverage for profile admin not found"),
        (500, "argus coverage returned 500"),
    ],
)
def test_get_viewport_coverage_error_raises(status, message):
    resp = MagicMock(status_code=status, text="boom")
    with patch("screenshot_client.httpx.AsyncClient") as mc:
        mc.return_value.__aenter__.return_value.get = AsyncMock(return_value=resp)
        with pytest.raises(UpstreamError, match=message):
            asyncio.run(get_viewport_coverage("admin"))


def test_add_screenshot_forwards_scope():
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {"id": "abc", "name": "x.png"}
    with patch("screenshot_client.httpx.AsyncClient") as mc:
        mc.return_value.__aenter__.return_value.post = AsyncMock(return_value=resp)
        asyncio.run(add_screenshot({"name": "x.png", "scope": "component"}))
        post_call = mc.return_value.__aenter__.return_value.post.call_args
    assert post_call.kwargs["json"]["scope"] == "component"


def test_get_screenshot_returns_record():
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {"id": "abc", "name": "x.png"}
    with patch("screenshot_client.httpx.AsyncClient") as mc:
        mc.return_value.__aenter__.return_value.get = AsyncMock(return_value=resp)
        result = asyncio.run(get_screenshot("abc"))
    assert result["id"] == "abc"


def test_get_screenshot_not_found_raises():
    resp = MagicMock()
    resp.status_code = 404
    with patch("screenshot_client.httpx.AsyncClient") as mc:
        mc.return_value.__aenter__.return_value.get = AsyncMock(return_value=resp)
        with pytest.raises(UpstreamError):
            asyncio.run(get_screenshot("missing"))


def test_get_screenshot_error_raises():
    resp = MagicMock()
    resp.status_code = 500
    resp.text = "boom"
    with patch("screenshot_client.httpx.AsyncClient") as mc:
        mc.return_value.__aenter__.return_value.get = AsyncMock(return_value=resp)
        with pytest.raises(UpstreamError):
            asyncio.run(get_screenshot("x"))


def test_delete_screenshot_returns_true():
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {"deleted": True}

    with patch("screenshot_client.httpx.AsyncClient") as mc:
        mc.return_value.__aenter__.return_value.delete = AsyncMock(return_value=resp)
        result = asyncio.run(delete_screenshot("abc"))

    assert result is True


def test_delete_screenshot_not_found_raises():
    resp = MagicMock()
    resp.status_code = 404

    with patch("screenshot_client.httpx.AsyncClient") as mc:
        mc.return_value.__aenter__.return_value.delete = AsyncMock(return_value=resp)
        with pytest.raises(UpstreamError):
            asyncio.run(delete_screenshot("missing"))


def test_get_screenshot_image_returns_bytes():
    image_resp = MagicMock()
    image_resp.status_code = 200
    image_resp.content = b"pngbytes"

    with (
        patch(
            "screenshot_client.get_screenshot",
            new_callable=AsyncMock,
            return_value={"url": "http://atlas/bytes?name=x.png"},
        ),
        patch("screenshot_client.httpx.AsyncClient") as mc,
    ):
        mc.return_value.__aenter__.return_value.get = AsyncMock(return_value=image_resp)
        result = asyncio.run(get_screenshot_image("abc"))

    assert result == b"pngbytes"


def test_get_screenshot_image_without_url_raises():
    with patch(
        "screenshot_client.get_screenshot",
        new_callable=AsyncMock,
        return_value={"url": None},
    ):
        with pytest.raises(UpstreamError):
            asyncio.run(get_screenshot_image("abc"))


def test_get_screenshot_image_non_200_raises():
    image_resp = MagicMock()
    image_resp.status_code = 500

    with (
        patch(
            "screenshot_client.get_screenshot",
            new_callable=AsyncMock,
            return_value={"url": "http://atlas/bytes?name=x.png"},
        ),
        patch("screenshot_client.httpx.AsyncClient") as mc,
    ):
        mc.return_value.__aenter__.return_value.get = AsyncMock(return_value=image_resp)
        with pytest.raises(UpstreamError):
            asyncio.run(get_screenshot_image("abc"))


def test_list_screenshots_returns_items():
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {"items": [{"id": "a"}]}

    with patch("screenshot_client.httpx.AsyncClient") as mc:
        mc.return_value.__aenter__.return_value.get = AsyncMock(return_value=resp)
        result = asyncio.run(list_screenshots())

    assert result == [{"id": "a"}]


def test_delete_screenshot_error_raises():
    resp = MagicMock()
    resp.status_code = 500
    resp.text = "boom"

    with patch("screenshot_client.httpx.AsyncClient") as mc:
        mc.return_value.__aenter__.return_value.delete = AsyncMock(return_value=resp)
        with pytest.raises(UpstreamError):
            asyncio.run(delete_screenshot("abc"))
