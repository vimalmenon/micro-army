import asyncio
import inspect
from unittest.mock import AsyncMock, MagicMock, patch

import issue_client
import linear_client
import mnemosyne_client
import pytest
from athena_client import UpstreamError
from config import settings
from sophia_models import BacklogItem


@pytest.mark.parametrize(
    "name",
    [
        "get_backlog",
        "create_issue",
        "update_state",
        "delete_issue",
        "get_issue",
        "update_issue",
        "update_priority",
        "find_user_by_email",
        "update_assignee",
    ],
)
def test_function_signatures_match(name):
    assert str(inspect.signature(getattr(linear_client, name))) == str(
        inspect.signature(getattr(mnemosyne_client, name))
    )


def test_get_backlog_shape_parity(monkeypatch):
    monkeypatch.setattr(mnemosyne_client.settings, "mnemosyne_api_key", "test-key")
    response = MagicMock(
        status_code=200,
        json=MagicMock(
            return_value={
                "items": [
                    {
                        "identifier": "COM-1",
                        "title": "T",
                        "description": "",
                        "created_at": "2026-12-16T00:00:00+00:00",
                        "created_by": "elara",
                        "started_at": None,
                        "completed_at": None,
                        "state": "Backlog",
                        "priority": 2,
                        "assignee": None,
                        "parent": None,
                        "url": None,
                        "labels": [],
                    }
                ],
                "total": 1,
                "next_cursor": None,
            }
        ),
    )

    with patch("mnemosyne_client.httpx.AsyncClient") as mock_client:
        mock_client.return_value.__aenter__.return_value.get = AsyncMock(
            return_value=response
        )
        items = asyncio.run(mnemosyne_client.get_backlog())

    assert len(items) == 1
    assert set(items[0].keys()) == {
        "identifier",
        "title",
        "description",
        "created_at",
        "created_by",
        "started_at",
        "completed_at",
        "state",
        "priority",
        "assignee",
        "parent",
        "url",
        "labels",
    }
    assert items[0]["created_by"] == "elara"
    assert BacklogItem(**items[0]).model_dump()["created_by"] == "elara"


def test_get_backlog_paginates(monkeypatch):
    monkeypatch.setattr(mnemosyne_client.settings, "mnemosyne_api_key", "test-key")
    page1 = MagicMock(
        status_code=200,
        json=MagicMock(
            return_value={
                "items": [{"identifier": "COM-1", "title": "T"}],
                "total": 2,
                "next_cursor": "250",
            }
        ),
    )
    page2 = MagicMock(
        status_code=200,
        json=MagicMock(
            return_value={
                "items": [{"identifier": "COM-2", "title": "U"}],
                "total": 2,
                "next_cursor": None,
            }
        ),
    )

    with patch("mnemosyne_client.httpx.AsyncClient") as mock_client:
        mock_client.return_value.__aenter__.return_value.get = AsyncMock(
            side_effect=[page1, page2]
        )
        items = asyncio.run(mnemosyne_client.get_backlog())

    assert len(items) == 2
    assert [item["identifier"] for item in items] == ["COM-1", "COM-2"]


def test_get_issue_shape_parity(monkeypatch):
    monkeypatch.setattr(mnemosyne_client.settings, "mnemosyne_api_key", "test-key")
    response = MagicMock(
        status_code=200,
        json=MagicMock(
            return_value={
                "identifier": "COM-1",
                "title": "T",
                "description": "D",
                "created_at": "c",
                "created_by": "elara",
                "state": "Todo",
                "assignee": "Alice",
            }
        ),
    )

    with patch("mnemosyne_client.httpx.AsyncClient") as mock_client:
        mock_client.return_value.__aenter__.return_value.get = AsyncMock(
            return_value=response
        )
        result = asyncio.run(mnemosyne_client.get_issue("COM-1"))

    assert set(result.keys()) == {
        "identifier",
        "title",
        "description",
        "created_at",
        "created_by",
        "state",
        "assignee_id",
        "assignee",
    }
    assert result["assignee_id"] is None
    assert result["created_by"] == "elara"


def test_issue_store_flag_selects_client(monkeypatch):
    monkeypatch.setattr(settings, "issue_store", "mnemosyne")
    assert issue_client._selected() is mnemosyne_client

    monkeypatch.setattr(settings, "issue_store", "linear")
    assert issue_client._selected() is linear_client


def test_missing_key_fail_soft(monkeypatch):
    monkeypatch.setattr(mnemosyne_client.settings, "mnemosyne_api_key", "")
    assert asyncio.run(mnemosyne_client.get_backlog()) == []


def test_create_issue(monkeypatch):
    monkeypatch.setattr(mnemosyne_client.settings, "mnemosyne_api_key", "test-key")
    response = MagicMock(
        status_code=201,
        json=MagicMock(return_value={"identifier": "COM-1", "url": None}),
    )

    with patch("mnemosyne_client.httpx.AsyncClient") as mock_client:
        mock_client.return_value.__aenter__.return_value.post = AsyncMock(
            return_value=response
        )
        result = asyncio.run(mnemosyne_client.create_issue("T", "d", 2, "COM-146"))

    assert result == {"identifier": "COM-1", "url": None}


def test_update_state(monkeypatch):
    monkeypatch.setattr(mnemosyne_client.settings, "mnemosyne_api_key", "test-key")
    response = MagicMock(
        status_code=200,
        json=MagicMock(return_value={"identifier": "COM-1", "state": "In Progress"}),
    )

    with patch("mnemosyne_client.httpx.AsyncClient") as mock_client:
        mock_client.return_value.__aenter__.return_value.post = AsyncMock(
            return_value=response
        )
        result = asyncio.run(mnemosyne_client.update_state("COM-1", "In Progress"))

    assert result == {"identifier": "COM-1", "state": "In Progress"}


def test_delete_issue(monkeypatch):
    monkeypatch.setattr(mnemosyne_client.settings, "mnemosyne_api_key", "test-key")
    response = MagicMock(
        status_code=200,
        json=MagicMock(return_value={"identifier": "COM-1", "deleted": True}),
    )

    with patch("mnemosyne_client.httpx.AsyncClient") as mock_client:
        mock_client.return_value.__aenter__.return_value.delete = AsyncMock(
            return_value=response
        )
        result = asyncio.run(mnemosyne_client.delete_issue("COM-1"))

    assert result == {"identifier": "COM-1", "deleted": True}


def test_update_issue(monkeypatch):
    monkeypatch.setattr(mnemosyne_client.settings, "mnemosyne_api_key", "test-key")
    response = MagicMock(
        status_code=200,
        json=MagicMock(return_value={"identifier": "COM-1", "title": "New"}),
    )

    with patch("mnemosyne_client.httpx.AsyncClient") as mock_client:
        mock_client.return_value.__aenter__.return_value.patch = AsyncMock(
            return_value=response
        )
        result = asyncio.run(mnemosyne_client.update_issue("COM-1", "New", "New desc"))

    assert result == {"identifier": "COM-1", "title": "New"}


def test_update_issue_noop(monkeypatch):
    monkeypatch.setattr(mnemosyne_client.settings, "mnemosyne_api_key", "test-key")
    assert asyncio.run(mnemosyne_client.update_issue("COM-1")) == {
        "identifier": "COM-1"
    }


def test_update_priority(monkeypatch):
    monkeypatch.setattr(mnemosyne_client.settings, "mnemosyne_api_key", "test-key")
    response = MagicMock(
        status_code=200,
        json=MagicMock(return_value={"identifier": "COM-1", "priority": 4}),
    )

    with patch("mnemosyne_client.httpx.AsyncClient") as mock_client:
        mock_client.return_value.__aenter__.return_value.post = AsyncMock(
            return_value=response
        )
        result = asyncio.run(mnemosyne_client.update_priority("COM-1", 4))

    assert result == {"identifier": "COM-1", "priority": 4}


def test_find_user_by_email_found(monkeypatch):
    monkeypatch.setattr(mnemosyne_client.settings, "mnemosyne_api_key", "test-key")
    response = MagicMock(
        status_code=200,
        json=MagicMock(
            return_value={"id": "a@x.com", "name": "Alice", "email": "a@x.com"}
        ),
    )

    with patch("mnemosyne_client.httpx.AsyncClient") as mock_client:
        mock_client.return_value.__aenter__.return_value.get = AsyncMock(
            return_value=response
        )
        result = asyncio.run(mnemosyne_client.find_user_by_email("a@x.com"))

    assert result == {"id": "a@x.com", "name": "Alice", "email": "a@x.com"}


def test_find_user_by_email_not_found(monkeypatch):
    monkeypatch.setattr(mnemosyne_client.settings, "mnemosyne_api_key", "test-key")
    response = MagicMock(status_code=404, json=MagicMock(return_value={}))

    with patch("mnemosyne_client.httpx.AsyncClient") as mock_client:
        mock_client.return_value.__aenter__.return_value.get = AsyncMock(
            return_value=response
        )
        result = asyncio.run(mnemosyne_client.find_user_by_email("a@x.com"))

    assert result == {}


def test_update_assignee(monkeypatch):
    monkeypatch.setattr(mnemosyne_client.settings, "mnemosyne_api_key", "test-key")
    response = MagicMock(
        status_code=200,
        json=MagicMock(return_value={"identifier": "COM-1", "assignee": "Alice"}),
    )

    with patch("mnemosyne_client.httpx.AsyncClient") as mock_client:
        mock_client.return_value.__aenter__.return_value.post = AsyncMock(
            return_value=response
        )
        result = asyncio.run(mnemosyne_client.update_assignee("COM-1", "a@x.com"))

    assert result == {"identifier": "COM-1", "assignee": "Alice"}


def test_mutation_missing_key_raises(monkeypatch):
    monkeypatch.setattr(mnemosyne_client.settings, "mnemosyne_api_key", "")

    with pytest.raises(UpstreamError):
        asyncio.run(mnemosyne_client.create_issue("T"))


def test_import_issues(monkeypatch):
    monkeypatch.setattr(mnemosyne_client.settings, "mnemosyne_api_key", "test-key")
    response = MagicMock(
        status_code=200,
        json=MagicMock(return_value={"imported": 2, "updated": 0, "total": 2}),
    )

    with patch("mnemosyne_client.httpx.AsyncClient") as mock_client:
        mock_client.return_value.__aenter__.return_value.post = AsyncMock(
            return_value=response
        )
        result = asyncio.run(
            mnemosyne_client.import_issues(
                [{"identifier": "COM-1"}, {"identifier": "COM-2"}]
            )
        )

    assert result == {"imported": 2, "updated": 0, "total": 2}


def test_import_issues_missing_key_raises(monkeypatch):
    monkeypatch.setattr(mnemosyne_client.settings, "mnemosyne_api_key", "")

    with pytest.raises(UpstreamError):
        asyncio.run(mnemosyne_client.import_issues([]))


def test_wrappers_delegate(monkeypatch):
    stub = MagicMock()
    stub.get_backlog = AsyncMock(return_value="get_backlog")
    stub.create_issue = AsyncMock(return_value="create_issue")
    stub.update_state = AsyncMock(return_value="update_state")
    stub.delete_issue = AsyncMock(return_value="delete_issue")
    stub.get_issue = AsyncMock(return_value="get_issue")
    stub.update_issue = AsyncMock(return_value="update_issue")
    stub.update_priority = AsyncMock(return_value="update_priority")
    stub.find_user_by_email = AsyncMock(return_value="find_user_by_email")
    stub.update_assignee = AsyncMock(return_value="update_assignee")
    monkeypatch.setattr(issue_client, "_selected", lambda: stub)

    assert asyncio.run(issue_client.get_backlog()) == "get_backlog"
    assert asyncio.run(issue_client.create_issue("T")) == "create_issue"
    assert asyncio.run(issue_client.update_state("COM-1", "Done")) == "update_state"
    assert asyncio.run(issue_client.delete_issue("COM-1")) == "delete_issue"
    assert asyncio.run(issue_client.get_issue("COM-1")) == "get_issue"
    assert asyncio.run(issue_client.update_issue("COM-1", "T")) == "update_issue"
    assert asyncio.run(issue_client.update_priority("COM-1", 2)) == "update_priority"
    assert (
        asyncio.run(issue_client.find_user_by_email("a@x.com")) == "find_user_by_email"
    )
    assert (
        asyncio.run(issue_client.update_assignee("COM-1", "a@x.com"))
        == "update_assignee"
    )
