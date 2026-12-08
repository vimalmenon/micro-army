"""Tests for search_client."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from athena_client import UpstreamError
from search_client import search


def _configured():
    """Patch the Google creds in so the httpx path is exercised."""
    return patch.multiple(
        "search_client.settings",
        google_search_api_key="test-key",
        google_search_cx="test-cx",
    )


def _patch_http(status: int, payload: dict):
    mock_resp = MagicMock()
    mock_resp.status_code = status
    mock_resp.json.return_value = payload
    patcher = patch("search_client.httpx.AsyncClient")
    mock_client = patcher.start()
    mock_client.return_value.__aenter__.return_value.get = AsyncMock(return_value=mock_resp)
    return patcher


class TestSearch:
    def test_maps_items(self):
        payload = {
            "items": [
                {"title": "T1", "link": "https://a", "snippet": "s1"},
                {"title": "T2", "link": "https://b", "snippet": "s2"},
            ]
        }
        with _configured():
            patcher = _patch_http(200, payload)
            try:
                result = asyncio.run(search("topic"))
            finally:
                patcher.stop()
        assert result == [
            {"title": "T1", "url": "https://a", "content": "s1"},
            {"title": "T2", "url": "https://b", "content": "s2"},
        ]

    def test_raises_on_error(self):
        with _configured():
            patcher = _patch_http(403, {"error": {"message": "forbidden"}})
            try:
                with pytest.raises(UpstreamError):
                    asyncio.run(search("topic"))
            finally:
                patcher.stop()

    def test_empty_when_unconfigured(self):
        with patch("search_client.settings.google_search_api_key", ""):
            assert asyncio.run(search("topic")) == []
