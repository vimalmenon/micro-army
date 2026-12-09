"""Tests for prometheus_api.py."""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from athena_client import UpstreamError
from prometheus_api import parse_lookback, query


class _Resp:
    def __init__(self, status_code, json_data=None, text=""):
        self.status_code = status_code
        self._json = json_data or {}
        self.text = text

    def json(self):
        return self._json


def test_parse_lookback():
    assert parse_lookback("24h") == 86400
    assert parse_lookback("7d") == 604800
    assert parse_lookback("1h") == 3600
    assert parse_lookback("bogus") == 86400


class TestQuery:
    def test_returns_result(self):
        payload = {"status": "success", "data": {"result": [{"metric": {}, "value": [1, "1"]}]}}
        mock_get = AsyncMock(return_value=_Resp(200, payload))
        with patch("prometheus_api.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.get = mock_get
            result = asyncio.run(query("up"))
        assert len(result) == 1

    def test_raises_on_500(self):
        mock_get = AsyncMock(return_value=_Resp(500))
        with patch("prometheus_api.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.get = mock_get
            with pytest.raises(UpstreamError):
                asyncio.run(query("up"))

    def test_raises_on_error_status(self):
        mock_get = AsyncMock(return_value=_Resp(200, {"status": "error", "error": "bad"}))
        with patch("prometheus_api.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.get = mock_get
            with pytest.raises(UpstreamError):
                asyncio.run(query("up"))
