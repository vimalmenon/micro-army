"""Tests for bulk priority and epic assignment endpoints (COM-2215)."""

import asyncio
from unittest.mock import AsyncMock

import po
import pytest
from athena_client import UpstreamError


@pytest.fixture
def bulk_mocks(monkeypatch):
    update_priority = AsyncMock()
    assign_epic = AsyncMock()
    ensure_editable = AsyncMock(return_value={"identifier": "COM-1"})
    audit = AsyncMock()
    update_issue = AsyncMock(return_value={})
    get_backlog = AsyncMock(
        return_value=[
            {"identifier": "COM-10", "title": "Epic", "parent": None, "state": "Open"},
            {
                "identifier": "COM-3",
                "title": "Child",
                "parent": "COM-10",
                "state": "Open",
            },
            {
                "identifier": "COM-1",
                "title": "Story",
                "parent": None,
                "state": "Open",
            },
            {
                "identifier": "COM-2",
                "title": "Story 2",
                "parent": None,
                "state": "Open",
            },
        ]
    )
    monkeypatch.setattr(po, "update_priority", update_priority)
    monkeypatch.setattr(po, "_ensure_editable", ensure_editable)
    monkeypatch.setattr(po, "_audit", audit)
    monkeypatch.setattr(po, "update_issue", update_issue)
    monkeypatch.setattr(po, "get_backlog", get_backlog)
    return {
        "update_priority": update_priority,
        "assign_epic": assign_epic,
        "ensure_editable": ensure_editable,
        "audit": audit,
        "update_issue": update_issue,
        "get_backlog": get_backlog,
    }


def test_bulk_priority_success_and_audit(bulk_mocks):
    bulk_mocks["update_priority"].side_effect = [
        {"identifier": "COM-1", "priority": 2},
        {"identifier": "COM-2", "priority": 2},
    ]

    async def run():
        return await po.bulk_update_priority(["COM-1", "COM-2"], 2)

    result = asyncio.run(run())
    assert result["priority"] == 2
    assert result["updated"] == [
        {"identifier": "COM-1", "priority": 2},
        {"identifier": "COM-2", "priority": 2},
    ]
    assert result["failed"] == []
    assert bulk_mocks["update_priority"].await_count == 2
    assert bulk_mocks["audit"].await_count == 2
    audit_calls = bulk_mocks["audit"].await_args_list
    assert audit_calls[0].args[0] == "story_priority"
    assert audit_calls[0].args[1] == "COM-1"
    assert audit_calls[0].kwargs["detail"] == "priority=2"
    assert audit_calls[1].args[1] == "COM-2"


def test_bulk_priority_partial_failure(bulk_mocks):
    bulk_mocks["update_priority"].side_effect = [
        {"identifier": "COM-1", "priority": 3},
        UpstreamError("clio down"),
    ]

    async def run():
        return await po.bulk_update_priority(["COM-1", "COM-2"], 3)

    result = asyncio.run(run())
    assert result["updated"] == [{"identifier": "COM-1", "priority": 3}]
    assert result["failed"] == [{"identifier": "COM-2", "error": "clio down"}]
    assert bulk_mocks["audit"].await_count == 1


def test_bulk_priority_rejects_invalid(bulk_mocks):
    async def run(identifiers, priority):
        return await po.bulk_update_priority(identifiers, priority)

    with pytest.raises(ValueError, match="priority must be 0-4"):
        asyncio.run(run(["COM-1"], -1))
    with pytest.raises(ValueError, match="priority must be 0-4"):
        asyncio.run(run(["COM-1"], 5))
    with pytest.raises(ValueError, match="priority must be 0-4"):
        asyncio.run(run(["COM-1"], True))
    with pytest.raises(ValueError, match="at least one story identifier"):
        asyncio.run(run([], 2))
    with pytest.raises(ValueError, match="at least one story identifier"):
        asyncio.run(run(["  "], 2))
    assert bulk_mocks["update_priority"].await_count == 0


def test_bulk_priority_dedupes_and_strips(bulk_mocks):
    bulk_mocks["update_priority"].side_effect = [
        {"identifier": "COM-1", "priority": 2},
        {"identifier": "COM-2", "priority": 2},
    ]

    async def run():
        return await po.bulk_update_priority(["COM-1", " COM-1 ", "COM-2"], 2)

    result = asyncio.run(run())
    assert result["updated"] == [
        {"identifier": "COM-1", "priority": 2},
        {"identifier": "COM-2", "priority": 2},
    ]
    assert bulk_mocks["update_priority"].await_count == 2


def test_bulk_priority_non_editable_failure(bulk_mocks):
    bulk_mocks["ensure_editable"].side_effect = [
        UpstreamError("story COM-1 is Done"),
        {"identifier": "COM-2"},
    ]
    bulk_mocks["update_priority"].side_effect = [
        {"identifier": "COM-2", "priority": 1},
    ]

    async def run():
        return await po.bulk_update_priority(["COM-1", "COM-2"], 1)

    result = asyncio.run(run())
    assert result["updated"] == [{"identifier": "COM-2", "priority": 1}]
    assert result["failed"] == [{"identifier": "COM-1", "error": "story COM-1 is Done"}]
    assert bulk_mocks["update_priority"].await_count == 1
    assert bulk_mocks["audit"].await_count == 1


def test_bulk_epic_assign_success_and_audit(bulk_mocks, monkeypatch):
    assign_epic = AsyncMock(
        side_effect=[
            {"identifier": "COM-1", "epic_identifier": "COM-10"},
            {"identifier": "COM-2", "epic_identifier": "COM-10"},
        ]
    )
    monkeypatch.setattr(po, "assign_story_to_epic", assign_epic)
    bulk_mocks["assign_epic"] = assign_epic
    bulk_mocks["assign_epic"].side_effect = [
        {"identifier": "COM-1", "epic_identifier": "COM-10"},
        {"identifier": "COM-2", "epic_identifier": "COM-10"},
    ]

    async def run():
        return await po.bulk_assign_epic(["COM-1", "COM-2"], "COM-10")

    result = asyncio.run(run())
    assert result["epic_identifier"] == "COM-10"
    assert result["updated"] == [
        {"identifier": "COM-1", "epic_identifier": "COM-10"},
        {"identifier": "COM-2", "epic_identifier": "COM-10"},
    ]
    assert result["failed"] == []
    assert bulk_mocks["assign_epic"].await_count == 2
    assert bulk_mocks["audit"].await_count == 2
    audit_calls = bulk_mocks["audit"].await_args_list
    assert audit_calls[0].args[0] == "story_epic_assign"
    assert audit_calls[0].args[1] == "COM-1"
    assert audit_calls[0].kwargs["detail"] == "epic=COM-10"


def test_bulk_epic_assign_partial_failure(bulk_mocks, monkeypatch):
    bulk_mocks["assign_epic"] = AsyncMock(
        side_effect=[
            ValueError("story COM-1 already has an epic"),
            {"identifier": "COM-2", "epic_identifier": "COM-10"},
        ]
    )
    monkeypatch.setattr(po, "assign_story_to_epic", bulk_mocks["assign_epic"])
    bulk_mocks["assign_epic"].side_effect = [
        ValueError("story COM-1 already has an epic"),
        {"identifier": "COM-2", "epic_identifier": "COM-10"},
    ]

    async def run():
        return await po.bulk_assign_epic(["COM-1", "COM-2"], "COM-10")

    result = asyncio.run(run())
    assert result["updated"] == [{"identifier": "COM-2", "epic_identifier": "COM-10"}]
    assert result["failed"] == [
        {"identifier": "COM-1", "error": "story COM-1 already has an epic"}
    ]
    assert bulk_mocks["audit"].await_count == 1


def test_bulk_epic_assign_rejects_invalid(bulk_mocks, monkeypatch):
    bulk_mocks["assign_epic"] = AsyncMock()
    monkeypatch.setattr(po, "assign_story_to_epic", bulk_mocks["assign_epic"])

    async def run(identifiers, epic):
        return await po.bulk_assign_epic(identifiers, epic)

    with pytest.raises(ValueError, match="epic identifier is required"):
        asyncio.run(run(["COM-1"], ""))
    with pytest.raises(ValueError, match="at least one story identifier"):
        asyncio.run(run([], "COM-10"))
    with pytest.raises(ValueError, match="at least one story identifier"):
        asyncio.run(run(["  "], "COM-10"))
    assert bulk_mocks["assign_epic"].await_count == 0


def test_assign_story_to_epic_audits(bulk_mocks):
    async def run():
        return await po.assign_story_to_epic("COM-1", "COM-10")

    result = asyncio.run(run())
    assert result == {"identifier": "COM-1", "epic_identifier": "COM-10"}
    assert bulk_mocks["update_issue"].await_count == 1
    assert bulk_mocks["audit"].await_count == 1
    call = bulk_mocks["audit"].await_args
    assert call.args[0] == "story_epic_assign"
    assert call.args[1] == "COM-1"
    assert call.kwargs["detail"] == "epic=COM-10"


def test_bulk_routes_admin_only(client, admin_headers, non_admin_headers):
    assert (
        client.post(
            "/po/stories/bulk-priority",
            json={"identifiers": ["COM-1"], "priority": 2},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/po/stories/bulk-priority",
            json={"identifiers": ["COM-1"], "priority": 2},
            headers=non_admin_headers,
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/po/stories/bulk-assign-epic",
            json={"identifiers": ["COM-1"], "epic_identifier": "COM-10"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/po/stories/bulk-assign-epic",
            json={"identifiers": ["COM-1"], "epic_identifier": "COM-10"},
            headers=non_admin_headers,
        ).status_code
        == 403
    )


def test_bulk_routes_success(client, admin_headers, monkeypatch):
    bulk_priority = AsyncMock(
        return_value={
            "updated": [{"identifier": "COM-1", "priority": 2}],
            "failed": [],
            "priority": 2,
            "actor": "admin",
        }
    )
    bulk_epic = AsyncMock(
        return_value={
            "updated": [{"identifier": "COM-1", "epic_identifier": "COM-10"}],
            "failed": [],
            "epic_identifier": "COM-10",
            "actor": "admin",
        }
    )
    monkeypatch.setattr("sophia_routes.bulk_update_priority", bulk_priority)
    monkeypatch.setattr("sophia_routes.bulk_assign_epic", bulk_epic)

    response = client.post(
        "/po/stories/bulk-priority",
        json={"identifiers": ["COM-1"], "priority": 2},
        headers=admin_headers,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["updated"] == [{"identifier": "COM-1", "priority": 2, "error": None}]
    assert body["failed"] == []
    assert body["priority"] == 2
    assert bulk_priority.await_count == 1

    response = client.post(
        "/po/stories/bulk-assign-epic",
        json={"identifiers": ["COM-1"], "epic_identifier": "COM-10"},
        headers=admin_headers,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["updated"] == [
        {"identifier": "COM-1", "epic_identifier": "COM-10", "error": None}
    ]
    assert body["failed"] == []
    assert body["epic_identifier"] == "COM-10"
    assert bulk_epic.await_count == 1


def test_bulk_routes_validation(client, admin_headers, monkeypatch):
    bulk_priority = AsyncMock(
        side_effect=ValueError("at least one story identifier is required")
    )
    bulk_epic = AsyncMock()
    monkeypatch.setattr("sophia_routes.bulk_update_priority", bulk_priority)
    monkeypatch.setattr("sophia_routes.bulk_assign_epic", bulk_epic)

    response = client.post(
        "/po/stories/bulk-priority",
        json={"identifiers": ["COM-1"], "priority": 5},
        headers=admin_headers,
    )
    assert response.status_code == 400
    assert "priority must be 0-4" in response.json()["detail"]
    assert bulk_priority.await_count == 0

    response = client.post(
        "/po/stories/bulk-priority",
        json={"identifiers": [], "priority": 2},
        headers=admin_headers,
    )
    assert response.status_code == 400
    assert "at least one story identifier" in response.json()["detail"]

    response = client.post(
        "/po/stories/bulk-assign-epic",
        json={"identifiers": ["COM-1"], "epic_identifier": ""},
        headers=admin_headers,
    )
    assert response.status_code == 422  # Pydantic min_length
    assert bulk_epic.await_count == 0


def test_bulk_routes_upstream(client, admin_headers, monkeypatch):
    bulk_priority = AsyncMock(side_effect=UpstreamError("clio down"))
    bulk_epic = AsyncMock(side_effect=ValueError("bad"))
    monkeypatch.setattr("sophia_routes.bulk_update_priority", bulk_priority)
    monkeypatch.setattr("sophia_routes.bulk_assign_epic", bulk_epic)

    response = client.post(
        "/po/stories/bulk-priority",
        json={"identifiers": ["COM-1"], "priority": 2},
        headers=admin_headers,
    )
    assert response.status_code == 502
    assert "clio down" in response.json()["detail"]

    response = client.post(
        "/po/stories/bulk-assign-epic",
        json={"identifiers": ["COM-1"], "epic_identifier": "COM-10"},
        headers=admin_headers,
    )
    assert response.status_code == 400
    assert "bad" in response.json()["detail"]
