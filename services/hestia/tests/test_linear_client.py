"""Tests for the Linear backlog client."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from athena_client import UpstreamError
from linear_client import (
    create_issue,
    delete_issue,
    fetch_all_issues,
    fetch_issues_page,
    find_user_by_email,
    get_backlog,
    get_issue,
    update_assignee,
    update_issue,
    update_priority,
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


def _import_page_response(nodes, *, cursor=None, has_next=False):
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "data": {
            "issues": {
                "nodes": nodes,
                "pageInfo": {"endCursor": cursor, "hasNextPage": has_next},
            }
        }
    }
    return mock_resp


class TestIssueImport:
    def test_normalizes_issue_and_returns_page_info(self, monkeypatch):
        monkeypatch.setattr("linear_client.settings.linear_api_key", "test-key")
        mock_resp = _import_page_response(
            [
                {
                    "id": "id-127",
                    "identifier": "COM-127",
                    "title": "Import issues",
                    "description": "Include comments and labels",
                    "createdAt": "2026-12-10T08:00:00Z",
                    "startedAt": "2026-12-11T08:00:00Z",
                    "completedAt": "2026-12-12T08:00:00Z",
                    "state": {"name": "Done"},
                    "priority": 2,
                    "assignee": {"name": "Avery"},
                    "parent": {"identifier": "COM-122"},
                    "url": "https://linear.app/example/issue/COM-127",
                    "labels": {"nodes": [{"name": "import"}]},
                    "comments": {
                        "nodes": [
                            {
                                "body": "Ready",
                                "user": {"name": "Sam"},
                                "createdAt": "2026-12-11T09:00:00Z",
                            }
                        ]
                    },
                }
            ],
            cursor="c1",
            has_next=True,
        )

        with patch("linear_client.httpx.AsyncClient") as mock_client:
            mock_client.return_value.__aenter__.return_value.post = AsyncMock(
                return_value=mock_resp
            )
            result = asyncio.run(fetch_issues_page())

        assert result == (
            [
                {
                    "linear_id": "id-127",
                    "identifier": "COM-127",
                    "title": "Import issues",
                    "description": "Include comments and labels",
                    "created_at": "2026-12-10T08:00:00Z",
                    "started_at": "2026-12-11T08:00:00Z",
                    "completed_at": "2026-12-12T08:00:00Z",
                    "state": "Done",
                    "priority": 2,
                    "assignee": "Avery",
                    "parent": "COM-122",
                    "url": "https://linear.app/example/issue/COM-127",
                    "labels": ["import"],
                    "comments": [
                        {
                            "author": "Sam",
                            "body": "Ready",
                            "created_at": "2026-12-11T09:00:00Z",
                        }
                    ],
                }
            ],
            "c1",
            True,
        )

    def test_missing_key_returns_empty_page(self, monkeypatch):
        monkeypatch.setattr("linear_client.settings.linear_api_key", "")
        assert asyncio.run(fetch_issues_page()) == ([], None, False)

    def test_fetch_all_follows_cursor(self, monkeypatch):
        monkeypatch.setattr("linear_client.settings.linear_api_key", "test-key")
        monkeypatch.setattr("linear_client.settings.linear_import_sleep", 0.2)
        first = _import_page_response(
            [{"identifier": "COM-127"}], cursor="c1", has_next=True
        )
        second = _import_page_response(
            [
                {
                    "identifier": "COM-128",
                    "state": None,
                    "assignee": None,
                    "parent": None,
                }
            ],
            cursor="c2",
        )
        post = AsyncMock(side_effect=[first, second])

        with (
            patch("linear_client.httpx.AsyncClient") as mock_client,
            patch("linear_client.asyncio.sleep", new_callable=AsyncMock) as sleep,
        ):
            mock_client.return_value.__aenter__.return_value.post = post
            issues = asyncio.run(fetch_all_issues())

        assert [issue["identifier"] for issue in issues] == ["COM-127", "COM-128"]
        assert (
            issues[1]["state"] is issues[1]["assignee"] is issues[1]["parent"] is None
        )
        assert [call.kwargs["json"]["variables"] for call in post.await_args_list] == [
            {"cursor": None},
            {"cursor": "c1"},
        ]
        sleep.assert_awaited_once_with(0.2)

    @pytest.mark.parametrize("status", [429, 503])
    def test_retries_then_succeeds(self, monkeypatch, status):
        monkeypatch.setattr("linear_client.settings.linear_api_key", "test-key")
        monkeypatch.setattr("linear_client.settings.linear_import_retry_backoff", 1.0)
        failed = MagicMock(status_code=status)
        success = _import_page_response([{"identifier": "COM-127"}])
        post = AsyncMock(side_effect=[failed, success])

        with (
            patch("linear_client.httpx.AsyncClient") as mock_client,
            patch("linear_client.asyncio.sleep", new_callable=AsyncMock) as sleep,
        ):
            mock_client.return_value.__aenter__.return_value.post = post
            issues, _, _ = asyncio.run(fetch_issues_page())

        sleep.assert_awaited_once_with(1.0)
        assert [issue["identifier"] for issue in issues] == ["COM-127"]

    def test_persistent_rate_limit_raises(self, monkeypatch):
        monkeypatch.setattr("linear_client.settings.linear_api_key", "test-key")
        monkeypatch.setattr("linear_client.settings.linear_import_retry_backoff", 1.0)
        post = AsyncMock(return_value=MagicMock(status_code=429, text="rate limited"))

        with (
            patch("linear_client.httpx.AsyncClient") as mock_client,
            patch("linear_client.asyncio.sleep", new_callable=AsyncMock) as sleep,
        ):
            mock_client.return_value.__aenter__.return_value.post = post
            with pytest.raises(UpstreamError, match="linear returned 429"):
                asyncio.run(fetch_issues_page(max_retries=2))

        assert post.await_count == 3
        assert [call.args for call in sleep.await_args_list] == [(1.0,), (2.0,)]


class TestUpdatePriority:
    def test_updates_priority(self, monkeypatch):
        monkeypatch.setattr("linear_client.settings.linear_api_key", "test-key")
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "data": {"issueUpdate": {"issue": {"identifier": "COM-127", "priority": 4}}}
        }

        with patch("linear_client.httpx.AsyncClient") as mock_client:
            mock_client.return_value.__aenter__.return_value.post = AsyncMock(
                return_value=mock_resp
            )
            result = asyncio.run(update_priority("COM-127", 4))

        assert result == {"identifier": "COM-127", "priority": 4}

    def test_missing_key_raises(self, monkeypatch):
        monkeypatch.setattr("linear_client.settings.linear_api_key", "")
        with pytest.raises(UpstreamError):
            asyncio.run(update_priority("COM-127", 4))


class TestFindUserByEmail:
    def test_finds_user(self, monkeypatch):
        monkeypatch.setattr("linear_client.settings.linear_api_key", "test-key")
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "data": {
                "users": {
                    "nodes": [
                        {"id": "u1", "name": "Alice", "email": "alice@x.com"},
                        {"id": "u2", "name": "Bob", "email": "bob@x.com"},
                    ]
                }
            }
        }

        with patch("linear_client.httpx.AsyncClient") as mock_client:
            mock_client.return_value.__aenter__.return_value.post = AsyncMock(
                return_value=mock_resp
            )
            result = asyncio.run(find_user_by_email("ALICE@x.com"))

        assert result == {"id": "u1", "name": "Alice", "email": "alice@x.com"}

    def test_no_match_returns_empty(self, monkeypatch):
        monkeypatch.setattr("linear_client.settings.linear_api_key", "test-key")
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "data": {
                "users": {"nodes": [{"id": "u2", "name": "Bob", "email": "bob@x.com"}]}
            }
        }

        with patch("linear_client.httpx.AsyncClient") as mock_client:
            mock_client.return_value.__aenter__.return_value.post = AsyncMock(
                return_value=mock_resp
            )
            result = asyncio.run(find_user_by_email("alice@x.com"))

        assert result == {}

    def test_missing_key_raises(self, monkeypatch):
        monkeypatch.setattr("linear_client.settings.linear_api_key", "")
        with pytest.raises(UpstreamError):
            asyncio.run(find_user_by_email("alice@x.com"))


class TestUpdateAssignee:
    def test_assigns_user(self, monkeypatch):
        monkeypatch.setattr("linear_client.settings.linear_api_key", "test-key")
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "data": {
                "issueUpdate": {
                    "issue": {
                        "identifier": "COM-127",
                        "assignee": {"id": "u1", "name": "Alice"},
                    }
                }
            }
        }

        with patch("linear_client.httpx.AsyncClient") as mock_client:
            mock_client.return_value.__aenter__.return_value.post = AsyncMock(
                return_value=mock_resp
            )
            result = asyncio.run(update_assignee("COM-127", "u1"))

        assert result == {"identifier": "COM-127", "assignee": "Alice"}

    def test_missing_key_raises(self, monkeypatch):
        monkeypatch.setattr("linear_client.settings.linear_api_key", "")
        with pytest.raises(UpstreamError):
            asyncio.run(update_assignee("COM-127", "u1"))
