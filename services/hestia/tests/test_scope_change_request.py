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
    ), patch.object(scr, "put_item", new=put_item), patch.object(
        scr, "list_change_requests", new=AsyncMock(return_value=[])
    ), patch.object(
        scr, "get_backlog", new=AsyncMock(return_value=[])
    ):
        result = asyncio.run(
            scr.create_change_request("new scope", in_scope=["a", "c"])
        )

    assert result["status"] == "Draft"
    assert result["created_at"] == result["requested_at"]
    assert result["updated_at"] == result["requested_at"]
    assert result["status_changed_at"] == result["created_at"]
    assert result["submitted_at"] is result["review_started_at"] is None
    assert result["sla_status"] == "not_applicable"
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
    ), patch.object(scr, "put_item", new=AsyncMock(return_value={})), patch.object(
        scr, "list_change_requests", new=AsyncMock(return_value=[])
    ), patch.object(
        scr, "get_backlog", new=AsyncMock(return_value=[])
    ):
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
        new=AsyncMock(return_value={"app": "x", "id": "scr-1", "status": "approved"}),
    ):
        result = asyncio.run(scr.get_change_request("scr-1"))

    assert result["id"] == "scr-1"
    assert "app" not in result
    assert result["sla_status"] == "closed"


def test_approve_applies_and_records():
    request = {
        "app": "x",
        "id": "scr-1",
        "status": "pending",
        "requested_at": "2026-01-01T00:00:00Z",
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
    ) as put_item:
        result = asyncio.run(scr.approve_change_request("scr-1", "vimal", "ok"))

    assert set_scope.await_args.kwargs["expected_version"] == 1
    assert result["status"] == "approved"
    assert result["reviewer"] == "vimal"
    assert result["applied_version"] == 2
    assert result["review_note"] == "ok"
    persisted = put_item.await_args.kwargs
    assert persisted["submitted_at"] == result["submitted_at"] == request["requested_at"]
    assert persisted["status_changed_at"] == result["reviewed_at"]
    assert result["sla_status"] == "closed"
    assert "sla_status" not in persisted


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
    assert result["status_changed_at"] == result["reviewed_at"]
    assert result["sla_status"] == "closed"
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


def test_build_scope_impact_analysis_simulates_allocations_sprint_and_warnings():
    backlog = [
        {
            "identifier": "COM-EPIC",
            "state": "In Progress",
            "title": "[admin] Epic alpha",
            "parent": None,
        },
        {
            "identifier": "COM-1",
            "state": "In Progress",
            "title": "[admin] Alpha work",
            "parent": "COM-EPIC",
        },
        {
            "identifier": "COM-2",
            "state": "Todo",
            "title": "[completeautomate] Beta work",
            "parent": None,
        },
        {
            "identifier": "COM-3",
            "state": "In Progress",
            "title": "[completeautomate] Unrelated work",
            "parent": None,
        },
        {
            "identifier": "COM-4",
            "state": "In Review",
            "title": "[vimalmenon] Review work",
            "parent": None,
        },
        {
            "identifier": "COM-5",
            "state": "Todo",
            "title": "Untagged alpha work",
            "parent": None,
        },
        {
            "identifier": "COM-6",
            "state": "Done",
            "title": "[admin] Finished work",
            "parent": None,
        },
    ]
    result = scr.build_scope_impact_analysis(
        backlog,
        _scope(in_scope=["alpha", "beta"], out_of_scope=["z"]),
        [],
        ["z", "alpha", "beta"],
        {"admin": 20, "vimalmenon": 30, "completeautomate": 50},
    )

    allocation = result["allocation_impact"]
    assert allocation["total_active_stories"] == 5
    assert allocation["untagged_active_count"] == 1
    assert allocation["projected_active_stories"] == 2
    by_name = {profile["name"]: profile for profile in allocation["profiles"]}
    assert by_name["admin"] == {
        "name": "admin",
        "target_pct": 20,
        "current_count": 1,
        "current_pct": 20.0,
        "affected_count": 1,
        "projected_count": 0,
        "projected_pct": 0.0,
        "delta_pct": -20.0,
        "over_allocated": False,
    }
    assert by_name["completeautomate"]["current_pct"] == 40.0
    assert by_name["completeautomate"]["projected_pct"] == 50.0
    assert by_name["completeautomate"]["over_allocated"] is False
    assert by_name["vimalmenon"]["projected_pct"] == 50.0
    assert by_name["vimalmenon"]["over_allocated"] is True

    sprint = result["active_sprint"]
    assert sprint["total_stories"] == 5
    assert sprint["affected_count"] == 3
    assert sprint["affected_story_ids"] == ["COM-1", "COM-2", "COM-5"]
    assert sprint["remaining_capacity"] == 2
    assert sprint["capacity_after_pct"] == 40.0
    assert sprint["states"] == {"In Progress": 2, "In Review": 1, "Todo": 2}

    assert [warning["kind"] for warning in result["warnings"]] == [
        "over_allocation",
        "active_sprint_conflict",
        "active_sprint_conflict",
    ]
    assert result["warnings"][0]["profile"] == "vimalmenon"
    assert result["warnings"][0]["target_pct"] == 30
    assert result["warnings"][0]["projected_pct"] == 50.0
    assert "exceeds its 30% PO allocation target" in result["warnings"][0]["message"]
    alpha_warning = next(
        warning for warning in result["warnings"] if warning["feature"] == "alpha"
    )
    assert alpha_warning["story_ids"] == ["COM-1", "COM-5"]
    assert "2 active sprint stories" in alpha_warning["message"]


def test_build_scope_impact_analysis_counts_story_once_for_overlapping_features():
    backlog = [
        {
            "identifier": "COM-1",
            "state": "Todo",
            "title": "[admin] alpha beta work",
            "parent": None,
        },
        {
            "identifier": "COM-2",
            "state": "In Progress",
            "title": "[vimalmenon] other work",
            "parent": None,
        },
    ]
    result = scr.build_scope_impact_analysis(
        backlog,
        _scope(in_scope=["alpha", "beta"]),
        [],
        ["z", "alpha", "beta"],
        {"admin": 100, "vimalmenon": 0, "completeautomate": 0},
    )

    assert result["active_sprint"]["affected_count"] == 1
    assert result["active_sprint"]["affected_story_ids"] == ["COM-1"]
    assert result["active_sprint"]["remaining_capacity"] == 1
    assert result["active_sprint"]["capacity_after_pct"] == 50.0
    conflicts = [
        warning
        for warning in result["warnings"]
        if warning["kind"] == "active_sprint_conflict"
    ]
    assert [warning["feature"] for warning in conflicts] == ["alpha", "beta"]
    assert all(warning["story_ids"] == ["COM-1"] for warning in conflicts)
    # Projected 100% for vimalmenon exceeds its 0% target.
    assert any(
        warning["kind"] == "over_allocation" and warning["profile"] == "vimalmenon"
        for warning in result["warnings"]
    )


def test_build_scope_impact_analysis_handles_empty_and_malformed_backlog():
    result = scr.build_scope_impact_analysis(
        [None, {"identifier": None, "state": "Todo"}, {"state": "Todo"}],
        _scope(in_scope=["alpha"]),
        [],
        ["z", "alpha"],
        {"admin": 20, "vimalmenon": 30, "completeautomate": 50},
    )

    assert result["allocation_impact"]["total_active_stories"] == 0
    assert result["allocation_impact"]["projected_active_stories"] == 0
    assert [
        profile["current_pct"] for profile in result["allocation_impact"]["profiles"]
    ] == [
        0.0,
        0.0,
        0.0,
    ]
    assert result["active_sprint"] == {
        "total_stories": 0,
        "affected_count": 0,
        "affected_story_ids": [],
        "remaining_capacity": 0,
        "capacity_after_pct": 0.0,
        "states": {},
    }
    assert result["warnings"] == []


def test_load_impact_allocations_uses_stored_and_falls_back_to_defaults():
    stored = {"admin": 40, "vimalmenon": 30, "completeautomate": 30}
    with patch.object(
        scr, "get_stored_allocations", new=AsyncMock(return_value=stored)
    ):
        assert asyncio.run(scr._load_impact_allocations()) == stored

    with patch.object(
        scr,
        "get_stored_allocations",
        new=AsyncMock(side_effect=RuntimeError("clio down")),
    ):
        assert asyncio.run(scr._load_impact_allocations()) == {
            "admin": 20,
            "vimalmenon": 30,
            "completeautomate": 50,
        }

    with patch.object(scr, "get_stored_allocations", new=AsyncMock(return_value=None)):
        assert asyncio.run(scr._load_impact_allocations()) == {
            "admin": 20,
            "vimalmenon": 30,
            "completeautomate": 50,
        }


def test_build_impact_preview_includes_scope_impact_sections():
    import feature_classifier
    import intent_router

    backlog = [
        {
            "identifier": "ARM-1",
            "state": "In Progress",
            "title": "[admin] beta work",
            "parent": None,
        },
        {
            "identifier": "ARM-2",
            "state": "Done",
            "title": "[admin] beta done",
            "parent": None,
        },
        {
            "identifier": "ARM-3",
            "state": "In Progress",
            "title": "[admin] unaffected work",
            "parent": None,
        },
    ]
    with (
        patch.object(scr, "get_backlog", new=AsyncMock(return_value=backlog)),
        patch.object(
            scr,
            "get_stored_allocations",
            new=AsyncMock(
                return_value={"admin": 20, "vimalmenon": 30, "completeautomate": 50}
            ),
        ),
        patch.object(
            feature_classifier,
            "rollup_story_features",
            new=AsyncMock(return_value={"features": []}),
        ),
        patch.object(feature_classifier, "match_feature", return_value="beta"),
        patch.object(scr, "feature_classifier", feature_classifier),
        patch.object(scr, "intent_router", intent_router),
        patch.object(intent_router, "INTENT_CATALOG", []),
    ):
        result = asyncio.run(
            scr.build_impact_preview(
                "scr-1",
                _scope(in_scope=["alpha", "beta"]),
                "current scope",
                ["alpha"],
                ["z", "beta"],
            )
        )

    assert result["allocation_impact"]["total_active_stories"] == 2
    assert result["allocation_impact"]["projected_active_stories"] == 1
    assert result["active_sprint"]["affected_story_ids"] == ["ARM-1"]
    assert [warning["kind"] for warning in result["warnings"]] == [
        "over_allocation",
        "active_sprint_conflict",
    ]
    assert result["warnings"][0]["profile"] == "admin"
    assert result["warnings"][0]["projected_pct"] == 100.0
    assert result["warnings"][1]["feature"] == "beta"
    assert result["rollups"][0]["affected_story_ids"] == ["ARM-1", "ARM-2"]


def test_build_impact_preview_omits_impact_when_backlog_unavailable():
    import feature_classifier
    import intent_router

    with (
        patch.object(
            scr, "get_backlog", new=AsyncMock(side_effect=RuntimeError("backend down"))
        ),
        patch.object(
            feature_classifier,
            "rollup_story_features",
            new=AsyncMock(return_value={"features": []}),
        ),
        patch.object(scr, "feature_classifier", feature_classifier),
        patch.object(scr, "intent_router", intent_router),
        patch.object(intent_router, "INTENT_CATALOG", []),
    ):
        result = asyncio.run(
            scr.build_impact_preview(
                "scr-1", _scope(), "current scope", ["a", "b"], ["z"]
            )
        )

    assert result["allocation_impact"] is None
    assert result["active_sprint"] is None
    assert result["warnings"] == []
