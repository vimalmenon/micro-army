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


def test_create_builds_draft_with_diff():
    put_item = AsyncMock(return_value={})
    with patch.object(
        scr, "get_scope", new=AsyncMock(return_value=_scope(text="old"))
    ), patch.object(scr, "put_item", new=put_item):
        result = asyncio.run(
            scr.create_change_request("new scope", in_scope=["a", "c"])
        )

    assert result["status"] == "Draft"
    assert result["created_at"] == result["requested_at"]
    assert result["updated_at"] == result["requested_at"]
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


def test_preview_missing_request_raises():
    with patch.object(
        scr, "get_change_request", new=AsyncMock(return_value=None)
    ), pytest.raises(UpstreamError):
        asyncio.run(scr.preview_change_request_impact("nope"))


def test_preview_non_pending_request_raises():
    with patch.object(
        scr,
        "get_change_request",
        new=AsyncMock(return_value={"status": "approved"}),
    ), pytest.raises(ValueError, match="not active"):
        asyncio.run(scr.preview_change_request_impact("scr-1"))


def test_build_impact_preview_returns_all_sections():
    import feature_classifier
    import intent_router

    backlog = [
        {"identifier": "ARM-1", "state": "In Progress", "title": "beta work"},
        {"identifier": "ARM-2", "state": "Done", "title": "beta work"},
    ]
    rollup = {"features": [{"feature": "beta", "done": 1, "total": 2}]}
    catalog = [
        {"key": "oracle", "label": "Business Oracle"},
        {"key": "general", "label": "General"},
    ]
    with patch.object(
        scr, "get_backlog", new=AsyncMock(return_value=backlog)
    ), patch.object(
        feature_classifier,
        "rollup_story_features",
        new=AsyncMock(return_value=rollup),
    ), patch.object(
        scr, "feature_classifier", feature_classifier
    ), patch.object(
        scr, "intent_router", intent_router
    ), patch.object(
        intent_router, "INTENT_CATALOG", catalog
    ):
        result = asyncio.run(
            scr.build_impact_preview(
                "scr-1",
                {
                    "version": 3,
                    "scope_text": "current scope",
                    "in_scope": ["alpha", "beta"],
                    "out_of_scope": ["z"],
                },
                "current scope",
                ["alpha"],
                ["z", "beta"],
            )
        )

    assert {"rollups", "intent_routes", "downstream_consumers"} <= result.keys()
    assert result["rollups"][0]["feature"] == "beta"
    assert result["rollups"][0]["effect"] == "removed_from_scope"
    assert result["rollups"][0]["affected_story_ids"] == ["ARM-1", "ARM-2"]
    assert result["rollups"][0]["done"] == 1
    assert result["rollups"][0]["total"] == 2


def test_build_impact_preview_added_feature_and_fail_soft():
    import feature_classifier
    import intent_router

    with patch.object(
        scr, "get_backlog", new=AsyncMock(side_effect=RuntimeError("boom"))
    ), patch.object(
        feature_classifier,
        "rollup_story_features",
        new=AsyncMock(side_effect=RuntimeError("boom")),
    ), patch.object(
        scr, "feature_classifier", feature_classifier
    ), patch.object(
        scr, "intent_router", intent_router
    ), patch.object(
        intent_router, "INTENT_CATALOG", []
    ):
        result = asyncio.run(
            scr.build_impact_preview(
                "scr-1",
                _scope(),
                "current scope",
                ["a", "b", "gamma"],
                ["z"],
            )
        )

    added = [r for r in result["rollups"] if r["effect"] == "added_to_scope"]
    assert [r["feature"] for r in added] == ["gamma"]
    assert added[0]["affected_story_ids"] == []
    assert result["intent_routes"] == []
    assert len(result["downstream_consumers"]) == 6


def test_scope_text_and_list_changes_affect_consumers():
    import feature_classifier
    import intent_router

    empty_rollup = {"features": []}
    catalog = [
        {"key": "oracle", "label": "Business Oracle"},
    ]
    with patch.object(scr, "get_backlog", new=AsyncMock(return_value=[])), patch.object(
        feature_classifier,
        "rollup_story_features",
        new=AsyncMock(return_value=empty_rollup),
    ), patch.object(scr, "feature_classifier", feature_classifier), patch.object(
        scr, "intent_router", intent_router
    ), patch.object(
        intent_router, "INTENT_CATALOG", catalog
    ):
        text_result = asyncio.run(
            scr.build_impact_preview(
                "scr-1",
                _scope(text="old"),
                "new",
                ["a", "b"],
                ["z"],
            )
        )
        list_result = asyncio.run(
            scr.build_impact_preview(
                "scr-2",
                _scope(text="old"),
                "old",
                ["a"],
                ["z", "b"],
            )
        )

    text_consumers = {
        item["name"]: item for item in text_result["downstream_consumers"]
    }
    list_consumers = {
        item["name"]: item for item in list_result["downstream_consumers"]
    }
    assert text_consumers["Oracle decision prompts"]["affected"] is True
    assert text_result["intent_routes"][0]["affected"] is True
    assert list_consumers["Oracle decision prompts"]["affected"] is False
    assert list_consumers["Scope drift check"]["affected"] is True
