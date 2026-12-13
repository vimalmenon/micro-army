import asyncio
from unittest.mock import AsyncMock, patch

import pytest
import scope_approval
import scope_simulation
from athena_client import UpstreamError


def test_canonical_diff_hash_is_deterministic():
    first = scope_simulation.canonical_diff_hash("new", ["a", "b"], ["c"], 1)
    second = scope_simulation.canonical_diff_hash("new", ["a", "b"], ["c"], 1)

    assert first == second
    assert len(first) == 64
    assert first == scope_simulation.canonical_diff_hash("new", ["b", "a"], ["c"], 1)
    assert first != scope_simulation.canonical_diff_hash("new", ["a", "b"], ["c"], 2)


def test_approve_missing_simulation_raises():
    with patch.object(
        scope_approval, "get_simulation", new=AsyncMock(return_value=None)
    ):
        with pytest.raises(UpstreamError):
            asyncio.run(scope_approval.approve_simulation("sim-x"))


def test_approve_not_staged_raises_valueerror():
    sim = {
        "id": "sim-1",
        "status": "applied",
        "base_version": 1,
        "proposed_scope_text": "new",
        "proposed_in_scope": [],
        "proposed_out_of_scope": [],
    }
    with patch.object(
        scope_approval, "get_simulation", new=AsyncMock(return_value=sim)
    ):
        with pytest.raises(ValueError):
            asyncio.run(scope_approval.approve_simulation("sim-1"))


def test_approve_drift_blocks():
    sim = {
        "id": "sim-1",
        "status": "staged",
        "base_version": 1,
        "proposed_scope_text": "new",
        "proposed_in_scope": ["admin"],
        "proposed_out_of_scope": [],
        "diff_hash": scope_simulation.canonical_diff_hash("new", ["admin"], [], 1),
    }
    with (
        patch.object(scope_approval, "get_simulation", new=AsyncMock(return_value=sim)),
        patch.object(
            scope_approval.oracle_scope,
            "get_scope",
            new=AsyncMock(return_value={"version": 2}),
        ),
        patch.object(scope_approval, "apply_simulation", new=AsyncMock()) as apply,
    ):
        with pytest.raises(scope_approval.ScopeDriftError):
            asyncio.run(scope_approval.approve_simulation("sim-1"))

        apply.assert_not_awaited()


def test_approve_happy_path_writes_audit():
    expected = scope_simulation.canonical_diff_hash("new", ["admin"], [], 1)
    sim = {
        "id": "sim-1",
        "status": "staged",
        "base_version": 1,
        "proposed_scope_text": "new",
        "proposed_in_scope": ["admin"],
        "proposed_out_of_scope": [],
        "diff_hash": expected,
    }
    applied = {
        **sim,
        "status": "applied",
        "applied_version": 2,
        "applied_at": "...",
        "audit_ref": "scope-sim:sim-1",
    }
    with (
        patch.object(scope_approval, "get_simulation", new=AsyncMock(return_value=sim)),
        patch.object(
            scope_approval.oracle_scope,
            "get_scope",
            new=AsyncMock(return_value={"version": 1}),
        ),
        patch.object(
            scope_approval, "apply_simulation", new=AsyncMock(return_value=applied)
        ) as apply,
        patch.object(scope_approval, "put_item", new=AsyncMock()) as put,
    ):
        result = asyncio.run(scope_approval.approve_simulation("sim-1", "vimal"))

    assert result["status"] == "applied"
    assert result["approver"] == "vimal"
    assert result["diff_hash"] == expected
    assert result["audit"]["decision"] == "approved"
    assert result["audit"]["approver"] == "vimal"
    assert result["audit"]["diff_hash"] == expected
    apply.assert_awaited_once_with("sim-1", updated_by="vimal")
    assert any(call.args[0] == "scope-approval-audit" for call in put.await_args_list)


def test_reject_happy_path_no_mutation():
    sim = {
        "id": "sim-1",
        "status": "staged",
        "base_version": 1,
        "proposed_scope_text": "new",
        "proposed_in_scope": [],
        "proposed_out_of_scope": [],
    }
    with (
        patch.object(scope_approval, "get_simulation", new=AsyncMock(return_value=sim)),
        patch.object(scope_approval, "apply_simulation", new=AsyncMock()) as apply,
        patch.object(scope_approval, "put_item", new=AsyncMock()) as put,
    ):
        result = asyncio.run(
            scope_approval.reject_simulation("sim-1", "vimal", "duplicate")
        )

    assert result["status"] == "rejected"
    assert result["rejected_by"] == "vimal"
    assert result["rejection_reason"] == "duplicate"
    assert result["audit"]["decision"] == "rejected"
    apply.assert_not_awaited()
    assert put.await_count >= 2


def test_reject_missing_simulation_raises():
    with patch.object(
        scope_approval, "get_simulation", new=AsyncMock(return_value=None)
    ):
        with pytest.raises(UpstreamError):
            asyncio.run(scope_approval.reject_simulation("sim-x"))
