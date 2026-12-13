"""Tests for the Linear backlog client."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from athena_client import UpstreamError
from linear_client import (
    create_issue,
    delete_issue,
    get_backlog,
    get_issue,
    update_issue,
    update_state,
)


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
                            "startedAt": "2026-12-10T08:00:00Z",
                            "completedAt": None,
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
        assert items[0]["started_at"] == "2026-12-10T08:00:00Z"
        assert items[0]["completed_at"] is None

    def test_parent_none_when_absent(self, monkeypatch):
        monkeypatch.setattr("linear_client.settings.linear_api_key", "test-key")
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "data": {
                "issues": {
                    "nodes": [
                        {"identifier": "COM-146", "title": "Epic", "parent": None}
                    ]
                }
            }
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


class TestCreateIssue:
    def test_creates_issue(self, monkeypatch):
        monkeypatch.setattr("linear_client.settings.linear_api_key", "test-key")
        team_resp = MagicMock()
        team_resp.status_code = 200
        team_resp.json.return_value = {"data": {"teams": {"nodes": [{"id": "team-1"}]}}}
        create_resp = MagicMock()
        create_resp.status_code = 200
        create_resp.json.return_value = {
            "data": {"issueCreate": {"issue": {"identifier": "COM-157", "url": "u"}}}
        }

        with patch("linear_client.httpx.AsyncClient") as mock_client:
            mock_client.return_value.__aenter__.return_value.post = AsyncMock(
                side_effect=[team_resp, create_resp]
            )
            result = asyncio.run(create_issue("New feature", "desc", 2, "COM-146"))

        assert result["identifier"] == "COM-157"
        assert result["url"] == "u"

    def test_missing_key_raises(self, monkeypatch):
        monkeypatch.setattr("linear_client.settings.linear_api_key", "")
        with pytest.raises(UpstreamError):
            asyncio.run(create_issue("New"))


class TestUpdateState:
    def test_updates_state(self, monkeypatch):
        monkeypatch.setattr("linear_client.settings.linear_api_key", "test-key")
        states_resp = MagicMock()
        states_resp.status_code = 200
        states_resp.json.return_value = {
            "data": {
                "workflowStates": {"nodes": [{"id": "sid", "name": "In Progress"}]}
            }
        }
        upd_resp = MagicMock()
        upd_resp.status_code = 200
        upd_resp.json.return_value = {
            "data": {
                "issueUpdate": {
                    "issue": {"identifier": "COM-127", "state": {"name": "In Progress"}}
                }
            }
        }

        with patch("linear_client.httpx.AsyncClient") as mock_client:
            mock_client.return_value.__aenter__.return_value.post = AsyncMock(
                side_effect=[states_resp, upd_resp]
            )
            result = asyncio.run(update_state("COM-127", "In Progress"))

        assert result == {"identifier": "COM-127", "state": "In Progress"}

    def test_missing_state_raises(self, monkeypatch):
        monkeypatch.setattr("linear_client.settings.linear_api_key", "test-key")
        states_resp = MagicMock()
        states_resp.status_code = 200
        states_resp.json.return_value = {
            "data": {"workflowStates": {"nodes": [{"id": "sid", "name": "Todo"}]}}
        }

        with patch("linear_client.httpx.AsyncClient") as mock_client:
            mock_client.return_value.__aenter__.return_value.post = AsyncMock(
                return_value=states_resp
            )
            with pytest.raises(UpstreamError):
                asyncio.run(update_state("COM-127", "Nope"))


class TestDeleteIssue:
    def test_deletes_issue(self, monkeypatch):
        monkeypatch.setattr("linear_client.settings.linear_api_key", "test-key")
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"data": {"issueDelete": {"success": True}}}

        with patch("linear_client.httpx.AsyncClient") as mock_client:
            mock_client.return_value.__aenter__.return_value.post = AsyncMock(
                return_value=mock_resp
            )
            result = asyncio.run(delete_issue("COM-127"))

        assert result == {"identifier": "COM-127", "deleted": True}

    def test_missing_key_raises(self, monkeypatch):
        monkeypatch.setattr("linear_client.settings.linear_api_key", "")
        with pytest.raises(UpstreamError):
            asyncio.run(delete_issue("COM-127"))


class TestGetIssue:
    def test_returns_issue(self, monkeypatch):
        monkeypatch.setattr("linear_client.settings.linear_api_key", "test-key")
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "data": {
                "issue": {
                    "identifier": "COM-127",
                    "title": "T",
                    "description": "D",
                    "state": {"name": "Todo"},
                }
            }
        }
        with patch("linear_client.httpx.AsyncClient") as mock_client:
            mock_client.return_value.__aenter__.return_value.post = AsyncMock(
                return_value=mock_resp
            )
            result = asyncio.run(get_issue("COM-127"))
        assert result["identifier"] == "COM-127"
        assert result["description"] == "D"


class TestUpdateIssue:
    def test_updates(self, monkeypatch):
        monkeypatch.setattr("linear_client.settings.linear_api_key", "test-key")
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "data": {
                "issueUpdate": {"issue": {"identifier": "COM-127", "title": "New"}}
            }
        }
        with patch("linear_client.httpx.AsyncClient") as mock_client:
            mock_client.return_value.__aenter__.return_value.post = AsyncMock(
                return_value=mock_resp
            )
            result = asyncio.run(update_issue("COM-127", "New", "New desc"))
        assert result["identifier"] == "COM-127"
