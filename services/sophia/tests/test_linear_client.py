"""Tests for the Linear backlog client."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from athena_client import UpstreamError
from linear_client import get_backlog


class TestGetBacklog:
    def test_returns_backlog_items(self, monkeypatch):
        monkeypatch.setattr("linear_client.settings.linear_api_key", "test-key")
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "data": {
                "issues": {
                    "nodes": [
                        {
                            "identifier": "COM-127",
                            "title": "S1.1 — Linear backlog reader",
                            "state": {"name": "Backlog"},
                            "priority": 2,
                            "parent": {"identifier": "COM-122"},
                            "url": "https://linear.app/completeautomate/issue/COM-127",
                        }
                    ]
                }
            }
        }

        with patch("linear_client.httpx.AsyncClient") as mock_client:
            mock_client.return_value.__aenter__.return_value.post = AsyncMock(
                return_value=mock_resp
            )
            items = asyncio.run(get_backlog())

        assert len(items) == 1
        assert items[0]["identifier"] == "COM-127"
        assert items[0]["state"] == "Backlog"
        assert items[0]["priority"] == 2
        assert items[0]["parent"] == "COM-122"

    def test_parent_none_when_absent(self, monkeypatch):
        monkeypatch.setattr("linear_client.settings.linear_api_key", "test-key")
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "data": {"issues": {"nodes": [{"identifier": "COM-146", "title": "Epic", "parent": None}]}}
        }

        with patch("linear_client.httpx.AsyncClient") as mock_client:
            mock_client.return_value.__aenter__.return_value.post = AsyncMock(
                return_value=mock_resp
            )
            items = asyncio.run(get_backlog())

        assert items[0]["parent"] is None

    def test_missing_key_returns_empty(self, monkeypatch):
        monkeypatch.setattr("linear_client.settings.linear_api_key", "")
        assert asyncio.run(get_backlog()) == []

    def test_non_200_raises(self, monkeypatch):
        monkeypatch.setattr("linear_client.settings.linear_api_key", "test-key")
        mock_resp = MagicMock()
        mock_resp.status_code = 500
        mock_resp.text = "boom"

        with patch("linear_client.httpx.AsyncClient") as mock_client:
            mock_client.return_value.__aenter__.return_value.post = AsyncMock(
                return_value=mock_resp
            )
            with pytest.raises(UpstreamError):
                asyncio.run(get_backlog())

    def test_graphql_errors_raises(self, monkeypatch):
        monkeypatch.setattr("linear_client.settings.linear_api_key", "test-key")
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"errors": [{"message": "nope"}]}

        with patch("linear_client.httpx.AsyncClient") as mock_client:
            mock_client.return_value.__aenter__.return_value.post = AsyncMock(
                return_value=mock_resp
            )
            with pytest.raises(UpstreamError):
                asyncio.run(get_backlog())
