import asyncio
from unittest.mock import AsyncMock, patch

import pytest
import scope_simulation
from athena_client import UpstreamError
from scope_validation import ScopeConflictError


def test_build_simulation_diff():
    diff = scope_simulation.build_simulation_diff(
        "old scope",
        "new scope",
        ["payments", "admin"],
        [],
        ["admin", "billing"],
        [],
        [
            {
                "identifier": "COM-1",
                "title": "Add payments gateway",
                "state": "In Progress",
                "labels": [],
            }
        ],
        {"Payments": "payments", "Admin": "admin"},
    )

    assert diff["scope_text_changed"] is True
    assert isinstance(diff["scope_text_unified"], str)
    assert diff["scope_text_unified"]
    assert diff["orphaned_count"] == 1
    assert diff["reclassified_count"] == 0
    assert diff["features"] == {"added": ["billing"], "removed": ["payments"]}
    assert diff["stories"][0]["identifier"] == "COM-1"
    assert diff["stories"][0]["effect"] == "orphaned"
    assert diff["focus_areas"] == [
        {"name": "Payments", "feature": "payments", "effect": "defocused"}
    ]


def test_build_simulation_diff_re_routes_intent_feature():
    diff = scope_simulation.build_simulation_diff(
        "old scope",
        "new scope",
        ["oracle"],
        [],
        [],
        [],
        [
            {
                "identifier": "COM-2",
                "title": "Ask the oracle for a decision",
                "state": "Todo",
                "labels": [],
            }
        ],
        {},
    )

    assert diff["stories"][0]["effect"] == "re-routed"
    assert diff["re_routed_count"] == 1
    assert diff["orphaned_count"] == 0
    assert diff["reclassified_count"] == 0


def test_simulate_requires_scope_text():
    with pytest.raises(ValueError, match="scope_text is required"):
        asyncio.run(scope_simulation.simulate_scope_change(""))


def test_simulate_conflict_does_not_persist():
    conflict = ScopeConflictError(
        [
            {
                "feature": "payments",
                "conflicting_story_ids": ["COM-1"],
                "message": "blocked",
            }
        ]
    )
    put_item = AsyncMock()

    with patch.object(
        scope_simulation.oracle_scope,
        "get_scope",
        new=AsyncMock(
            return_value={
                "version": 1,
                "scope_text": "current",
                "in_scope": ["payments"],
                "out_of_scope": [],
            }
        ),
    ), patch.object(
        scope_simulation.scope_validation,
        "validate_scope_change",
        new=AsyncMock(side_effect=conflict),
    ), patch.object(
        scope_simulation, "put_item", new=put_item
    ):
        result = asyncio.run(scope_simulation.simulate_scope_change("new", in_scope=[]))

    assert result["status"] == "invalid"
    assert result["errors"]
    assert not put_item.called


def test_simulate_happy_path_persists_only_simulation():
    put_item = AsyncMock()

    with patch.object(
        scope_simulation.oracle_scope,
        "get_scope",
        new=AsyncMock(
            return_value={
                "version": 1,
                "scope_text": "current",
                "in_scope": ["payments"],
                "out_of_scope": [],
            }
        ),
    ), patch.object(
        scope_simulation.scope_validation,
        "validate_scope_change",
        new=AsyncMock(
            return_value={"conflicts": [], "warnings": [], "archived_story_ids": []}
        ),
    ), patch.object(
        scope_simulation.linear_client,
        "get_backlog",
        new=AsyncMock(
            return_value=[
                {
                    "identifier": "COM-1",
                    "title": "Add payments gateway",
                    "state": "In Progress",
                    "labels": [],
                }
            ]
        ),
    ), patch.object(
        scope_simulation.focus_areas,
        "list_focus_areas",
        new=AsyncMock(return_value={"features": {}}),
    ), patch.object(
        scope_simulation, "put_item", new=put_item
    ):
        result = asyncio.run(scope_simulation.simulate_scope_change("new", in_scope=[]))

    assert result["status"] == "staged"
    assert result["diff"]["features"]["removed"] == ["payments"]
    put_item.assert_awaited_once()
    assert put_item.await_args.args[0] == "scope-simulation"
    assert put_item.await_args.args[0] != "oracle-scope"


def test_apply_missing_simulation_raises():
    with patch.object(
        scope_simulation,
        "get_simulation",
        new=AsyncMock(return_value=None),
    ), pytest.raises(UpstreamError):
        asyncio.run(scope_simulation.apply_simulation("sim-missing"))


def test_apply_happy_path():
    simulation = {
        "id": "sim-1",
        "status": "staged",
        "base_version": 1,
        "proposed_scope_text": "new",
        "proposed_in_scope": ["admin"],
        "proposed_out_of_scope": ["old"],
        "diff": {},
    }
    set_scope = AsyncMock(return_value={"version": 2})
    put_item = AsyncMock()

    with patch.object(
        scope_simulation,
        "get_simulation",
        new=AsyncMock(return_value=simulation),
    ), patch.object(
        scope_simulation.oracle_scope,
        "set_scope",
        new=set_scope,
    ), patch.object(
        scope_simulation, "put_item", new=put_item
    ):
        result = asyncio.run(scope_simulation.apply_simulation("sim-1", "vimal"))

    set_scope.assert_awaited_once_with(
        "new",
        ["admin"],
        ["old"],
        updated_by="vimal",
        expected_version=1,
    )
    assert result["status"] == "applied"
    assert result["audit_ref"] == "scope-sim:sim-1"
