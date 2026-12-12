import asyncio
from unittest.mock import AsyncMock, patch

import oracle_scope
import pytest
import scope_change_request as scr
from athena_client import UpstreamError


def _scope(version=1, text="current scope", in_scope=None, out_of_scope=None):
    return {
        "version": version,
        "scope_text": text,
        "in_scope": in_scope or ["a", "b"],
        "out_of_scope": out_of_scope or ["z"],
        "history": [],
        "updated_by": "admin",
        "updated_at": "2025",
    }


def test_create_requires_text():
    with patch.object(scr, "get_scope", new=AsyncMock(return_value=_scope())):
        with pytest.raises(ValueError):
            asyncio.run(scr.create_change_request(""))


def test_create_builds_pending_with_diff():
    put_item = AsyncMock(return_value={})
    with patch.object(
        scr, "get_scope", new=AsyncMock(return_value=_scope(text="old"))
    ), patch.object(scr, "put_item", new=put_item):
        result = asyncio.run(
            scr.create_change_request("new scope", in_scope=["a", "c"])
        )

    assert result["status"] == "pending"
    assert result["base_version"] == 1
    assert result["proposed_scope_text"] == "new scope"
    assert result["diff"]["scope_text"]["changed"] is True
    assert result["diff"]["in_scope"]["added"] == ["c"]
    assert result["diff"]["in_scope"]["removed"] == ["b"]
    assert result["applied_version"] is None
    assert result["reviewer"] is None
    put_item.assert_awaited_once()


def test_create_uses_current_lists_when_none():
    with patch.object(
        scr,
        "get_scope",
        new=AsyncMock(return_value=_scope(in_scope=["a"], out_of_scope=["z"])),
    ), patch.object(scr, "put_item", new=AsyncMock(return_value={})):
        result = asyncio.run(scr.create_change_request("new scope", in_scope=None))

    assert result["proposed_in_scope"] == ["a"]


def test_list_requests_filters_status():
    items = [
        {"app": "x", "id": "scr-1", "status": "pending"},
        {"app": "x", "id": "scr-2", "status": "approved"},
    ]
    with patch.object(scr, "query_items", new=AsyncMock(return_value=items)):
        pending = asyncio.run(scr.list_change_requests("pending"))
        all_requests = asyncio.run(scr.list_change_requests())

    assert len(pending) == 1
    assert pending[0]["id"] == "scr-1"
    assert "app" not in pending[0]
    assert len(all_requests) == 2


def test_get_request_none():
    with patch.object(scr, "get_item", new=AsyncMock(return_value=None)):
        assert asyncio.run(scr.get_change_request("nope")) is None


def test_get_request_strips_app():
    with patch.object(
        scr,
        "get_item",
        new=AsyncMock(return_value={"app": "x", "id": "scr-1", "status": "pending"}),
    ):
        result = asyncio.run(scr.get_change_request("scr-1"))

    assert result["id"] == "scr-1"
    assert "app" not in result


def test_approve_applies_and_records():
    request = {
        "app": "x",
        "id": "scr-1",
        "status": "pending",
        "base_version": 1,
        "proposed_scope_text": "new",
        "proposed_in_scope": ["a"],
        "proposed_out_of_scope": ["z"],
    }
    set_scope = AsyncMock(
        return_value={"version": 2, **_scope(version=2, text="new", in_scope=["a"])}
    )
    with patch.object(
        scr, "get_item", new=AsyncMock(return_value=request)
    ), patch.object(scr, "set_scope", new=set_scope), patch.object(
        scr, "put_item", new=AsyncMock(return_value={})
    ):
        result = asyncio.run(scr.approve_change_request("scr-1", "vimal", "ok"))

    assert set_scope.await_args.kwargs["expected_version"] == 1
    assert result["status"] == "approved"
    assert result["reviewer"] == "vimal"
    assert result["applied_version"] == 2
    assert result["review_note"] == "ok"


def test_approve_not_pending_raises():
    request = {"app": "x", "id": "scr-1", "status": "approved"}
    set_scope = AsyncMock()
    with patch.object(
        scr, "get_item", new=AsyncMock(return_value=request)
    ), patch.object(scr, "set_scope", new=set_scope), pytest.raises(ValueError):
        asyncio.run(scr.approve_change_request("scr-1"))

    set_scope.assert_not_awaited()


def test_approve_missing_raises():
    with patch.object(scr, "get_item", new=AsyncMock(return_value=None)), pytest.raises(
        UpstreamError
    ):
        asyncio.run(scr.approve_change_request("nope"))


def test_approve_propagates_version_conflict():
    request = {
        "app": "x",
        "id": "scr-1",
        "status": "pending",
        "base_version": 1,
        "proposed_scope_text": "new",
        "proposed_in_scope": ["a"],
        "proposed_out_of_scope": ["z"],
    }
    with patch.object(
        scr, "get_item", new=AsyncMock(return_value=request)
    ), patch.object(
        scr,
        "set_scope",
        new=AsyncMock(side_effect=oracle_scope.ScopeVersionConflict(1, 2)),
    ), pytest.raises(
        oracle_scope.ScopeVersionConflict
    ):
        asyncio.run(scr.approve_change_request("scr-1"))


def test_reject_updates_status():
    request = {"app": "x", "id": "scr-1", "status": "pending"}
    set_scope = AsyncMock()
    with patch.object(
        scr, "get_item", new=AsyncMock(return_value=request)
    ), patch.object(scr, "put_item", new=AsyncMock(return_value={})), patch.object(
        scr, "set_scope", new=set_scope
    ):
        result = asyncio.run(scr.reject_change_request("scr-1", "vimal", "no"))

    assert result["status"] == "rejected"
    assert result["reviewer"] == "vimal"
    assert result["review_note"] == "no"
    set_scope.assert_not_awaited()


def test_reject_not_pending_raises():
    request = {"app": "x", "id": "scr-1", "status": "rejected"}
    with patch.object(
        scr, "get_item", new=AsyncMock(return_value=request)
    ), pytest.raises(ValueError):
        asyncio.run(scr.reject_change_request("scr-1"))
