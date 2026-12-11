import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from athena_client import UpstreamError
from screenshot_client import add_screenshot, get_screenshot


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
