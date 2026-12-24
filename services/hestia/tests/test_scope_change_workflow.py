"""Tests for scope change request intake approval workflow (COM-967)."""

import asyncio
from copy import deepcopy
from unittest.mock import AsyncMock, patch

import pytest
from scope_change_lifecycle import ReviewerRequiredError, TransitionConflictError

import scope_change_intake as intake


def _profile():
    return {"name": "admin", "allocations": {}}


def _request(**overrides):
    base = {
        "id": "scr-intake-1",
        "requester": "alice@example.com",
        "profile_id": "admin",
        "change_type": "add",
        "focus_areas": ["feature-x"],
        "rationale": "Need this",
        "acceptance_criteria": "It ships",
        "status": "pending_approval",
        "submitted_by": "alice@example.com",
        "correlation_id": "corr-1",
        "created_at": "2026-12-23T10:00:00+00:00",
        "updated_at": "2026-12-23T10:00:00+00:00",
        "is_admin_submission": False,
        "reviewer": None,
        "reviewers": [],
        "required_approvals": 1,
        "approval_status": "pending",
        "approvals": [],
        "sign_off": None,
        "approved_by": None,
        "approved_at": None,
        "rejected_by": None,
        "rejected_at": None,
        "rejection_rationale": "",
        "applied_by": None,
        "applied_at": None,
        "history": [],
    }
    return {**base, **overrides}


@pytest.fixture
def store():
    docs = {}

    async def get(app, request_id):
        item = docs.get((app, request_id))
        return deepcopy(item) if item else None

    async def put(app, request_id, **fields):
        docs[(app, request_id)] = {
            "app": app,
            "id": request_id,
            **deepcopy(fields),
        }

    async def query(app):
        return [
            deepcopy(item) for (namespace, _), item in docs.items() if namespace == app
        ]

    with (
        patch.object(intake, "get_item", AsyncMock(side_effect=get)),
        patch.object(intake, "put_item", AsyncMock(side_effect=put)),
        patch.object(intake, "query_items", AsyncMock(side_effect=query)),
        patch.object(intake, "get_profile", AsyncMock(return_value=_profile())),
        patch.object(intake, "record_profile_change", AsyncMock(return_value={})),
    ):
        yield docs


async def _create(store, **kwargs):
    return await intake.create_scope_change_intake(
        requester="alice@example.com",
        profile_id="admin",
        change_type="add",
        focus_areas=["feature-x"],
        rationale="Need this",
        acceptance_criteria="It ships",
        submitted_by="alice@example.com",
        **kwargs,
    )


def test_assign_reviewer_moves_to_under_review_and_tracks_assignment(store):
    created = asyncio.run(_create(store))
    assert created["status"] == "pending_approval"
    assert created["approval_status"] == "pending"

    assigned = asyncio.run(
        intake.assign_reviewer(created["id"], "reviewer@example.com", actor="admin")
    )
    assert assigned["status"] == "under_review"
    assert assigned["reviewer"] == "reviewer@example.com"
    assert assigned["reviewers"] == ["reviewer@example.com"]
    assert assigned["required_approvals"] == 1
    assert assigned["approval_status"] == "pending"
    assert assigned["history"][-1]["action"] == "reviewers_assigned"
    assert assigned["history"][-1]["actor"] == "admin"
    assert assigned["history"][-1]["reviewers"] == ["reviewer@example.com"]

    persisted = asyncio.run(intake.get_scope_change_intake_request(created["id"]))
    assert persisted["status"] == "under_review"
    assert persisted["reviewers"] == ["reviewer@example.com"]


def test_assign_multiple_reviewers_requires_required_signoffs(store):
    created = asyncio.run(_create(store))
    assigned = asyncio.run(
        intake.assign_reviewers(
            created["id"], ["alice", "bob"], actor="admin", required_approvals=2
        )
    )
    assert assigned["reviewers"] == ["alice", "bob"]
    assert assigned["required_approvals"] == 2

    first = asyncio.run(
        intake.approve_scope_change_intake(
            created["id"], reviewer="alice", rationale="looks good"
        )
    )
    assert first["status"] == "under_review"
    assert first["approval_status"] == "partially_approved"
    assert first["approved_by"] is None
    assert first["sign_off"] is None
    assert len(first["approvals"]) == 1

    second = asyncio.run(
        intake.approve_scope_change_intake(
            created["id"], reviewer="bob", rationale="ship it"
        )
    )
    assert second["status"] == "approved"
    assert second["approval_status"] == "approved"
    assert second["approved_by"] == "bob"
    assert second["approved_at"] is not None
    assert second["sign_off"]["reviewers"] == ["alice", "bob"]
    assert len(second["sign_off"]["approvals"]) == 2
    assert second["history"][-1]["action"] == "approved"


def test_approve_requires_assigned_reviewer(store):
    created = asyncio.run(_create(store))
    with pytest.raises(ReviewerRequiredError) as exc_info:
        asyncio.run(intake.approve_scope_change_intake(created["id"], reviewer="alice"))
    assert exc_info.value.requested_status == "approved"
    assert "Assign a reviewer" in str(exc_info.value)

    assigned = asyncio.run(intake.assign_reviewer(created["id"], "alice"))
    with pytest.raises(intake.ReviewerNotAssignedError) as exc_info:
        asyncio.run(
            intake.approve_scope_change_intake(assigned["id"], reviewer="mallory")
        )
    assert exc_info.value.to_detail()["error"] == "reviewer_not_assigned"

    with pytest.raises(ValueError, match="reviewer id is required"):
        asyncio.run(intake.assign_reviewers(created["id"], ["", " "]))


def test_approve_requires_reviewer_when_multiple_assigned(store):
    created = asyncio.run(_create(store))
    asyncio.run(intake.assign_reviewers(created["id"], ["alice", "bob"]))
    with pytest.raises(ReviewerRequiredError):
        asyncio.run(intake.approve_scope_change_intake(created["id"]))


def test_duplicate_reviewer_decision_is_rejected(store):
    created = asyncio.run(_create(store))
    asyncio.run(intake.assign_reviewers(created["id"], ["alice", "bob"]))
    asyncio.run(intake.approve_scope_change_intake(created["id"], reviewer="alice"))
    with pytest.raises(intake.IntakeApprovalError, match="already recorded"):
        asyncio.run(intake.approve_scope_change_intake(created["id"], reviewer="alice"))


def test_reject_records_reviewer_and_blocks_apply(store):
    created = asyncio.run(_create(store))
    asyncio.run(intake.assign_reviewer(created["id"], "alice"))
    rejected = asyncio.run(
        intake.reject_scope_change_intake(
            created["id"], reviewer="alice", rationale="out of scope"
        )
    )
    assert rejected["status"] == "rejected"
    assert rejected["approval_status"] == "rejected"
    assert rejected["rejected_by"] == "alice"
    assert rejected["rejected_at"] is not None
    assert rejected["rejection_rationale"] == "out of scope"
    assert rejected["approvals"][-1]["decision"] == "rejected"
    with pytest.raises(intake.IntakeSignOffRequiredError):
        asyncio.run(intake.apply_scope_change_intake(created["id"]))
    with pytest.raises(TransitionConflictError):
        asyncio.run(intake.approve_scope_change_intake(created["id"], reviewer="alice"))


def test_reject_requires_assigned_reviewer(store):
    created = asyncio.run(_create(store))
    with pytest.raises(ReviewerRequiredError):
        asyncio.run(intake.reject_scope_change_intake(created["id"], reviewer="alice"))
    asyncio.run(intake.assign_reviewers(created["id"], ["alice", "bob"]))
    with pytest.raises(ReviewerRequiredError):
        asyncio.run(intake.reject_scope_change_intake(created["id"]))
    with pytest.raises(intake.ReviewerNotAssignedError):
        asyncio.run(
            intake.reject_scope_change_intake(created["id"], reviewer="mallory")
        )


def test_apply_is_blocked_until_signoff_then_marks_applied(store):
    created = asyncio.run(_create(store))

    with pytest.raises(intake.IntakeSignOffRequiredError) as exc_info:
        asyncio.run(intake.apply_scope_change_intake(created["id"], actor="admin"))
    assert exc_info.value.to_detail()["error"] == "signoff_required"
    unchanged = asyncio.run(intake.get_scope_change_intake_request(created["id"]))
    assert unchanged["status"] == "pending_approval"

    asyncio.run(intake.assign_reviewer(created["id"], "alice"))
    with pytest.raises(intake.IntakeSignOffRequiredError):
        asyncio.run(intake.apply_scope_change_intake(created["id"]))

    asyncio.run(
        intake.approve_scope_change_intake(
            created["id"], reviewer="alice", rationale="approved"
        )
    )
    applied = asyncio.run(
        intake.apply_scope_change_intake(created["id"], actor="release-bot")
    )
    assert applied["status"] == "applied"
    assert applied["applied_by"] == "release-bot"
    assert applied["applied_at"] is not None
    assert applied["sign_off"]["reviewers"] == ["alice"]
    assert applied["history"][-1]["action"] == "applied"
    assert applied["history"][-1]["actor"] == "release-bot"
    intake.record_profile_change.assert_awaited()

    with pytest.raises(intake.IntakeSignOffRequiredError):
        asyncio.run(intake.apply_scope_change_intake(created["id"]))


def test_apply_audit_failure_is_fail_soft(store):
    created = asyncio.run(_create(store))
    asyncio.run(intake.assign_reviewer(created["id"], "alice"))
    asyncio.run(intake.approve_scope_change_intake(created["id"], reviewer="alice"))
    with patch.object(
        intake,
        "record_profile_change",
        AsyncMock(side_effect=RuntimeError("audit unavailable")),
    ):
        applied = asyncio.run(intake.apply_scope_change_intake(created["id"]))
    assert applied["status"] == "applied"


def test_transition_flow_and_conflicts(store):
    created = asyncio.run(_create(store))
    with pytest.raises(TransitionConflictError) as exc_info:
        asyncio.run(intake.transition_scope_change_intake(created["id"], "bogus"))
    assert exc_info.value.current_status == "pending_approval"
    assert exc_info.value.requested_status == "bogus"

    with pytest.raises(ReviewerRequiredError):
        asyncio.run(
            intake.transition_scope_change_intake(created["id"], "under_review")
        )

    review = asyncio.run(
        intake.transition_scope_change_intake(
            created["id"], "under_review", reviewer="alice", actor="admin"
        )
    )
    assert review["status"] == "under_review"
    assert review["reviewers"] == ["alice"]

    approved = asyncio.run(
        intake.transition_scope_change_intake(
            created["id"], "approved", reviewer="alice", rationale="ok"
        )
    )
    assert approved["status"] == "approved"
    assert approved["sign_off"] is not None

    applied = asyncio.run(
        intake.transition_scope_change_intake(created["id"], "applied", actor="ops")
    )
    assert applied["status"] == "applied"

    with pytest.raises(TransitionConflictError):
        asyncio.run(
            intake.transition_scope_change_intake(
                created["id"], "approved", reviewer="alice"
            )
        )


def test_transition_rejected_path(store):
    created = asyncio.run(_create(store))
    asyncio.run(
        intake.transition_scope_change_intake(
            created["id"], "under_review", reviewer="alice"
        )
    )
    rejected = asyncio.run(
        intake.transition_scope_change_intake(
            created["id"], "rejected", reviewer="alice", rationale="no"
        )
    )
    assert rejected["status"] == "rejected"
    assert rejected["rejection_rationale"] == "no"


def test_reviewer_assignment_conflicts_and_validation(store):
    created = asyncio.run(_create(store))
    with pytest.raises(ValueError, match="required_approvals"):
        asyncio.run(
            intake.assign_reviewers(created["id"], ["alice"], required_approvals=2)
        )
    with pytest.raises(ValueError, match="strings"):
        asyncio.run(intake.assign_reviewers(created["id"], [123]))
    with pytest.raises(ValueError, match="reviewer id is required"):
        asyncio.run(intake.assign_reviewers(created["id"], [" "]))

    asyncio.run(intake.assign_reviewers(created["id"], ["alice"]))
    asyncio.run(intake.approve_scope_change_intake(created["id"], reviewer="alice"))
    with pytest.raises(TransitionConflictError):
        asyncio.run(intake.assign_reviewer(created["id"], "bob"))
    with pytest.raises(TransitionConflictError):
        asyncio.run(
            intake.transition_scope_change_intake(
                created["id"], "under_review", reviewer="bob"
            )
        )


def test_workflow_alias_functions_and_unknown_request(store):
    assert intake.approve_intake_request is intake.approve_scope_change_intake
    assert intake.reject_intake_request is intake.reject_scope_change_intake
    assert intake.apply_intake_request is intake.apply_scope_change_intake
    assert intake.transition_intake_request is intake.transition_scope_change_intake
    with pytest.raises(ValueError, match="not found"):
        asyncio.run(intake.assign_reviewer("missing", "alice"))
    with pytest.raises(ValueError, match="not found"):
        asyncio.run(intake.approve_scope_change_intake("missing", reviewer="alice"))


def test_workflow_routes(client, admin_headers, store):
    request = _request()
    store[(intake.SCOPE_CHANGE_INTAKE_APP, request["id"])] = request
    response = client.post(
        f"/api/v1/scope/change-requests/intake/{request['id']}/reviewers",
        headers=admin_headers,
        json={"reviewers": ["alice"], "required_approvals": 1},
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "under_review"
    assert response.json()["reviewers"] == ["alice"]

    response = client.post(
        f"/api/v1/scope/change-requests/intake/{request['id']}/approve",
        headers=admin_headers,
        json={"reviewer": "alice", "rationale": "Looks good"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "approved"
    assert response.json()["sign_off"]["reviewers"] == ["alice"]

    conflict = client.post(
        f"/api/v1/scope/change-requests/intake/{request['id']}/transition",
        headers=admin_headers,
        json={"to_status": "under_review", "reviewer": "bob"},
    )
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["current_status"] == "approved"

    applied = client.post(
        f"/api/v1/scope/change-requests/intake/{request['id']}/apply",
        headers=admin_headers,
        json={"actor": "admin"},
    )
    assert applied.status_code == 200, applied.text
    assert applied.json()["status"] == "applied"


def test_workflow_routes_validation_and_auth(client, admin_headers, store):
    request = _request()
    store[(intake.SCOPE_CHANGE_INTAKE_APP, request["id"])] = request
    path = f"/api/v1/scope/change-requests/intake/{request['id']}"
    assert (
        client.post(
            f"{path}/approve",
            headers=admin_headers,
            json={"reviewer": "alice"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            f"{path}/apply", headers=admin_headers, json={"actor": "admin"}
        ).status_code
        == 400
    )
    assert (
        client.post(
            f"{path}/reviewers",
            headers=admin_headers,
            json={"reviewers": []},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/v1/scope/change-requests/intake/missing/approve",
            headers=admin_headers,
            json={"reviewer": "alice"},
        ).status_code
        == 404
    )
    assert client.post(
        f"{path}/reviewers", json={"reviewers": ["alice"]}
    ).status_code in (401, 403)
    alias = client.post(
        f"{path}/assign-reviewer",
        headers=admin_headers,
        json={"reviewer": "alice"},
    )
    assert alias.status_code == 200, alias.text
    reject = client.post(
        f"{path}/reject",
        headers=admin_headers,
        json={"reviewer": "alice", "rationale": "No"},
    )
    assert reject.status_code == 200, reject.text
    assert reject.json()["status"] == "rejected"
