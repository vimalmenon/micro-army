import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

from store import get_screenshot


def test_get_screenshot_returns_record():
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {"item": {"app": "screenshots", "id": "abc", "name": "x.png", "scene": "admin", "website": "admin"}}
    with patch("store.httpx.AsyncClient") as mc:
        mc.return_value.__aenter__.return_value.get = AsyncMock(return_value=resp)
        result = asyncio.run(get_screenshot("abc"))
    assert result["id"] == "abc"
    assert result["name"] == "x.png"
    assert "app" not in result


def test_get_screenshot_not_found_returns_none():
    resp = MagicMock()
    resp.status_code = 404
    resp.json.return_value = {}
    with patch("store.httpx.AsyncClient") as mc:
        mc.return_value.__aenter__.return_value.get = AsyncMock(return_value=resp)
        result = asyncio.run(get_screenshot("missing"))
    assert result is None
