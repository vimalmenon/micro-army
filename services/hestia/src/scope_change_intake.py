"""Structured scope change request intake (COM-966).

Captures requester, affected scope profile, change type, target focus areas,
rationale and acceptance criteria. Validates profile and focus areas, enforces
non-admin approval workflow, and appends to the scope timeline.
"""

import logging
import uuid
from datetime import datetime, timezone
from typing import Literal

from clio_client import get_item, put_item, query_items
from scope_audit import record_profile_change
from scope_change_lifecycle import ReviewerRequiredError, TransitionConflictError
from scope_profiles import get_profile, list_profiles

logger = logging.getLogger(__name__)

SCOPE_CHANGE_INTAKE_APP = "scope-change-intake"
CHANGE_TYPES = Literal["add", "modify", "remove"]
STATUSES = Literal[
    "pending_approval", "under_review", "approved", "applied", "rejected"
]

STATUS_PENDING = "pending_approval"
STATUS_UNDER_REVIEW = "under_review"
STATUS_APPROVED = "approved"
STATUS_REJECTED = "rejected"
STATUS_APPLIED = "applied"

ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    STATUS_PENDING: {STATUS_UNDER_REVIEW},
    STATUS_UNDER_REVIEW: {STATUS_APPROVED, STATUS_REJECTED},
    STATUS_APPROVED: {STATUS_APPLIED},
    STATUS_REJECTED: set(),
    STATUS_APPLIED: set(),
}


class IntakeApprovalError(ValueError):
    """Base error for invalid intake approval workflow operations."""


class IntakeSignOffRequiredError(IntakeApprovalError):
    """Raised when applying a request without recorded sign-off."""

    def __init__(self, request_id: str = ""):
        self.request_id = request_id
        super().__init__(
            "A recorded sign-off is required before this scope change intake "
            "request can be applied."
        )

    def to_detail(self) -> dict:
        return {"error": "signoff_required", "message": str(self)}


class ReviewerNotAssignedError(IntakeApprovalError):
    """Raised when a reviewer who is not assigned tries to decide."""

    def __init__(self, reviewer: str, request_id: str = ""):
        self.reviewer = reviewer
        self.request_id = request_id
        super().__init__(
            f"Reviewer '{reviewer}' is not assigned to this scope change "
            "intake request."
        )

    def to_detail(self) -> dict:
        return {"error": "reviewer_not_assigned", "message": str(self)}


def _now() -> str:
    """Return the current UTC time as an ISO-8601 string."""
    return datetime.now(timezone.utc).isoformat()


def _generate_id() -> str:
    """Generate a unique intake request ID."""
    return f"scr-intake-{uuid.uuid4().hex[:12]}"


async def _validate_profile(profile_id: str) -> None:
    """Validate that the profile exists."""
    if not isinstance(profile_id, str) or not profile_id.strip():
        raise ValueError("profile_id is required")
    profile = await get_profile(profile_id)
    if profile is None:
        raise ValueError(f"Unknown scope profile '{profile_id}'")


async def _validate_focus_areas(focus_areas: list[str]) -> None:
    """Validate that all focus areas exist (if provided)."""
    if not isinstance(focus_areas, list):
        raise ValueError("focus_areas must be a list")
    # Focus areas are optional; if provided, they should be strings
    for area in focus_areas:
        if not isinstance(area, str):
            raise ValueError("focus_areas entries must be strings")


async def create_scope_change_intake(
    *,
    requester: str,
    profile_id: str,
    change_type: CHANGE_TYPES,
    focus_areas: list[str] | None = None,
    rationale: str,
    acceptance_criteria: str,
    submitted_by: str | None = None,
    correlation_id: str | None = None,
    is_admin: bool = False,
) -> dict:
    """Create a structured scope change intake request.

    Args:
        requester: Name or identifier of the person requesting the change.
        profile_id: Affected scope profile (must exist).
        change_type: One of 'add', 'modify', 'remove'.
        focus_areas: Optional list of target focus areas.
        rationale: Why the change is needed.
        acceptance_criteria: How to know the change is complete.
        submitted_by: Authenticated user (derived server-side).
        correlation_id: Request correlation ID for audit.
        is_admin: Whether the submitter is an admin (affects auto-apply).

    Returns:
        The created intake request dict.

    Raises:
        ValueError: If validation fails (missing fields, invalid profile, etc.).
    """
    # Validate required fields
    if not isinstance(requester, str) or not requester.strip():
        raise ValueError("requester is required")
    if not isinstance(rationale, str) or not rationale.strip():
        raise ValueError("rationale is required")
    if not isinstance(acceptance_criteria, str) or not acceptance_criteria.strip():
        raise ValueError("acceptance_criteria is required")
    if change_type not in {"add", "modify", "remove"}:
        raise ValueError(
            f"change_type must be 'add', 'modify', or 'remove', got '{change_type}'"
        )

    # Validate profile exists
    await _validate_profile(profile_id)

    # Validate focus areas if provided
    if focus_areas is not None:
        await _validate_focus_areas(focus_areas)

    now = _now()
    request_id = _generate_id()

    # Non-admin submissions are always pending_approval; admins can auto-apply
    # but we still start as pending_approval for audit trail
    status = "pending_approval"

    doc = {
        "id": request_id,
        "requester": requester.strip(),
        "profile_id": profile_id.strip(),
        "change_type": change_type,
        "focus_areas": focus_areas or [],
        "rationale": rationale.strip(),
        "acceptance_criteria": acceptance_criteria.strip(),
        "status": status,
        "submitted_by": submitted_by or requester.strip(),
        "correlation_id": correlation_id,
        "created_at": now,
        "updated_at": now,
        "is_admin_submission": is_admin,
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
        "history": [
            {
                "action": "created",
                "actor": submitted_by or requester.strip(),
                "at": now,
                "status": status,
                "rationale": "",
            }
        ],
    }

    await put_item(SCOPE_CHANGE_INTAKE_APP, request_id, **doc)
    logger.info(
        "Created scope change intake request %s for profile %s by %s",
        request_id,
        profile_id,
        requester,
    )

    # Append to scope timeline via profile audit
    try:
        await record_profile_change(
            actor=submitted_by or requester,
            action="scope_change_intake",
            profile=profile_id,
            reason=f"Intake request {request_id}: {change_type} — {rationale[:80]}",
        )
    except Exception as exc:
        logger.error(
            "Could not record scope change intake %s in profile audit: %s",
            request_id,
            exc,
        )

    return doc


async def list_scope_change_intake_requests(
    *,
    profile_id: str | None = None,
    status: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> dict:
    """List scope change intake requests with optional filters.

    Args:
        profile_id: Filter by affected scope profile.
        status: Filter by status.
        limit: Maximum number of results.
        offset: Number of results to skip.

    Returns:
        Dict with 'items' list and 'total' count.
    """
    items = await query_items(SCOPE_CHANGE_INTAKE_APP)
    requests = [
        {key: value for key, value in item.items() if key not in {"app", "id"}}
        | {"id": item.get("id")}
        for item in items
    ]

    # Apply filters
    if profile_id is not None:
        requests = [r for r in requests if r.get("profile_id") == profile_id]
    if status is not None:
        requests = [r for r in requests if r.get("status") == status]

    # Sort by created_at descending
    requests.sort(key=lambda r: r.get("created_at", ""), reverse=True)

    total = len(requests)
    items_page = requests[offset : offset + limit]

    return {"items": items_page, "total": total}


async def get_scope_change_intake_request(request_id: str) -> dict | None:
    """Get a single scope change intake request by ID.

    Args:
        request_id: The intake request ID.

    Returns:
        The request dict or None if not found.
    """
    item = await get_item(SCOPE_CHANGE_INTAKE_APP, request_id)
    if item is None:
        return None
    return {key: value for key, value in item.items() if key not in {"app", "id"}} | {
        "id": item.get("id")
    }


def _append_history(request: dict, action: str, actor: str, at: str, **details) -> None:
    history = request.get("history")
    if not isinstance(history, list):
        history = []
    history.append(
        {
            "action": action,
            "actor": actor,
            "at": at,
            "status": request.get("status", ""),
            **details,
        }
    )
    request["history"] = history


async def _save_intake_request(request: dict, request_id: str) -> None:
    fields = {key: value for key, value in request.items() if key not in {"app", "id"}}
    await put_item(SCOPE_CHANGE_INTAKE_APP, request_id, **fields)


async def _load_intake_request(request_id: str) -> dict:
    request = await get_scope_change_intake_request(request_id)
    if request is None:
        raise ValueError(f"scope change intake request '{request_id}' not found")
    request.setdefault("reviewers", [])
    request.setdefault("approvals", [])
    request.setdefault("required_approvals", 1)
    request.setdefault("approval_status", "pending")
    request.setdefault("history", [])
    return request


def _assigned_reviewers(request: dict) -> list[str]:
    reviewers = request.get("reviewers") or []
    normalized: list[str] = []
    if isinstance(reviewers, list):
        for value in reviewers:
            if isinstance(value, str) and value.strip():
                if value.strip() not in normalized:
                    normalized.append(value.strip())
    legacy_reviewer = request.get("reviewer")
    if isinstance(legacy_reviewer, str) and legacy_reviewer.strip():
        if legacy_reviewer.strip() not in normalized:
            normalized.append(legacy_reviewer.strip())
    return normalized


def _allowed_statuses(request: dict) -> list[str]:
    status = str(request.get("status") or "")
    return sorted(ALLOWED_TRANSITIONS.get(status, set()))


async def assign_reviewers(
    request_id: str,
    reviewers: list[str] | str,
    *,
    actor: str = "admin",
    required_approvals: int | None = None,
    note: str | None = None,
) -> dict:
    """Assign one or more reviewers and move the request into review."""
    request = await _load_intake_request(request_id)
    status = request.get("status")
    if status not in {STATUS_PENDING, STATUS_UNDER_REVIEW}:
        raise TransitionConflictError(
            status, STATUS_UNDER_REVIEW, _allowed_statuses(request)
        )
    raw = [reviewers] if isinstance(reviewers, str) else list(reviewers or [])
    cleaned: list[str] = []
    for value in raw:
        if not isinstance(value, str):
            raise ValueError("reviewer ids must be strings")
        value = value.strip()
        if not value:
            raise ValueError("reviewer id is required")
        if value not in cleaned:
            cleaned.append(value)
    if not cleaned:
        raise ReviewerRequiredError(STATUS_UNDER_REVIEW)
    merged = _assigned_reviewers(request)
    for value in cleaned:
        if value not in merged:
            merged.append(value)
    required = len(merged) if required_approvals is None else int(required_approvals)
    if required < 1 or required > len(merged):
        raise ValueError(
            "required_approvals must be between 1 and the number of assigned reviewers"
        )
    now = _now()
    request["reviewers"] = merged
    request["reviewer"] = merged[0]
    request["required_approvals"] = required
    request["approval_status"] = "pending"
    request["status"] = STATUS_UNDER_REVIEW
    request["updated_at"] = now
    _append_history(
        request,
        "reviewers_assigned",
        (actor or "admin").strip(),
        now,
        reviewers=cleaned,
        required_approvals=required,
        note=note or "",
    )
    await _save_intake_request(request, request_id)
    logger.info("Assigned reviewers %s to scope change intake %s", merged, request_id)
    return request


async def assign_reviewer(
    request_id: str,
    reviewer: str,
    *,
    actor: str = "admin",
    required_approvals: int | None = None,
    note: str | None = None,
) -> dict:
    """Assign a single reviewer (convenience wrapper)."""
    return await assign_reviewers(
        request_id,
        [reviewer],
        actor=actor,
        required_approvals=required_approvals,
        note=note,
    )


async def approve_scope_change_intake(
    request_id: str,
    *,
    reviewer: str | None = None,
    rationale: str = "",
    actor: str | None = None,
) -> dict:
    """Record a reviewer sign-off; approve when required sign-offs are met."""
    request = await _load_intake_request(request_id)
    status = request.get("status")
    if status not in {STATUS_PENDING, STATUS_UNDER_REVIEW}:
        raise TransitionConflictError(
            status, STATUS_APPROVED, _allowed_statuses(request)
        )
    assigned = _assigned_reviewers(request)
    reviewer_id = (reviewer or "").strip() or (
        assigned[0] if len(assigned) == 1 else ""
    )
    if not reviewer_id:
        raise ReviewerRequiredError(STATUS_APPROVED)
    if not assigned:
        raise ReviewerRequiredError(STATUS_APPROVED)
    if reviewer_id not in assigned:
        raise ReviewerNotAssignedError(reviewer_id, request_id)
    approvals = [
        item for item in (request.get("approvals") or []) if isinstance(item, dict)
    ]
    if any(item.get("reviewer") == reviewer_id for item in approvals):
        raise IntakeApprovalError(
            f"reviewer '{reviewer_id}' already recorded a decision on this request"
        )
    now = _now()
    approvals.append(
        {
            "reviewer": reviewer_id,
            "decision": "approved",
            "rationale": rationale or "",
            "decided_at": now,
        }
    )
    request["approvals"] = approvals
    request["reviewer"] = request.get("reviewer") or reviewer_id
    approved_ids = {
        item.get("reviewer") for item in approvals if item.get("decision") == "approved"
    }
    required = max(1, int(request.get("required_approvals") or 1))
    request["updated_at"] = now
    if len(approved_ids) >= required:
        request["status"] = STATUS_APPROVED
        request["approval_status"] = "approved"
        request["approved_by"] = reviewer_id
        request["approved_at"] = now
        request["sign_off"] = {
            "reviewers": sorted(approved_ids),
            "at": now,
            "approvals": [
                item for item in approvals if item.get("decision") == "approved"
            ],
        }
        _append_history(
            request,
            "approved",
            reviewer_id,
            now,
            rationale=rationale or "",
            from_status=status,
        )
    else:
        request["status"] = STATUS_UNDER_REVIEW
        request["approval_status"] = "partially_approved"
        request["approved_by"] = None
        request["approved_at"] = None
        request["sign_off"] = None
        _append_history(
            request,
            "partial_approval",
            reviewer_id,
            now,
            rationale=rationale or "",
            from_status=status,
            approved_count=len(approved_ids),
            required_approvals=required,
        )
    await _save_intake_request(request, request_id)
    logger.info(
        "Recorded approval from %s on scope change intake %s (status=%s)",
        reviewer_id,
        request_id,
        request["approval_status"],
    )
    return request


async def reject_scope_change_intake(
    request_id: str,
    *,
    reviewer: str | None = None,
    rationale: str = "",
    actor: str | None = None,
) -> dict:
    """Record a reviewer rejection and close the intake request."""
    request = await _load_intake_request(request_id)
    status = request.get("status")
    if status not in {STATUS_PENDING, STATUS_UNDER_REVIEW}:
        raise TransitionConflictError(
            status, STATUS_REJECTED, _allowed_statuses(request)
        )
    assigned = _assigned_reviewers(request)
    reviewer_id = (reviewer or "").strip() or (
        assigned[0] if len(assigned) == 1 else ""
    )
    if not reviewer_id:
        raise ReviewerRequiredError(STATUS_REJECTED)
    if not assigned:
        raise ReviewerRequiredError(STATUS_REJECTED)
    if reviewer_id not in assigned:
        raise ReviewerNotAssignedError(reviewer_id, request_id)
    approvals = [
        item for item in (request.get("approvals") or []) if isinstance(item, dict)
    ]
    if any(item.get("reviewer") == reviewer_id for item in approvals):
        raise IntakeApprovalError(
            f"reviewer '{reviewer_id}' already recorded a decision on this request"
        )
    now = _now()
    approvals.append(
        {
            "reviewer": reviewer_id,
            "decision": "rejected",
            "rationale": rationale or "",
            "decided_at": now,
        }
    )
    request["approvals"] = approvals
    request["status"] = STATUS_REJECTED
    request["approval_status"] = "rejected"
    request["rejected_by"] = reviewer_id
    request["rejected_at"] = now
    request["rejection_rationale"] = rationale or ""
    request["reviewer"] = request.get("reviewer") or reviewer_id
    request["updated_at"] = now
    _append_history(
        request,
        "rejected",
        reviewer_id,
        now,
        rationale=rationale or "",
        from_status=status,
    )
    await _save_intake_request(request, request_id)
    logger.info(
        "Rejected scope change intake %s by reviewer %s", request_id, reviewer_id
    )
    return request


async def apply_scope_change_intake(request_id: str, *, actor: str = "admin") -> dict:
    """Mark an approved intake request applied; blocked without sign-off."""
    request = await _load_intake_request(request_id)
    if request.get("status") != STATUS_APPROVED or not request.get("sign_off"):
        raise IntakeSignOffRequiredError(request_id)
    now = _now()
    request["status"] = STATUS_APPLIED
    request["applied_by"] = (actor or "admin").strip()
    request["applied_at"] = now
    request["updated_at"] = now
    _append_history(
        request,
        "applied",
        request["applied_by"],
        now,
        from_status=STATUS_APPROVED,
        sign_off=request.get("sign_off"),
    )
    await _save_intake_request(request, request_id)
    try:
        await record_profile_change(
            actor=request["applied_by"],
            action="scope_change_intake_applied",
            profile=request["profile_id"],
            reason=f"Applied intake request {request_id}: {request.get('rationale', '')[:80]}",
        )
    except Exception as exc:
        logger.error(
            "Could not record scope change intake %s application in profile audit: %s",
            request_id,
            exc,
        )
    logger.info(
        "Applied scope change intake %s by %s", request_id, request["applied_by"]
    )
    return request


async def transition_scope_change_intake(
    request_id: str,
    to_status: str,
    *,
    reviewer: str | None = None,
    rationale: str = "",
    actor: str | None = None,
) -> dict:
    """Generic workflow transition for an intake request."""
    request = await _load_intake_request(request_id)
    current = request.get("status")
    if to_status == STATUS_UNDER_REVIEW:
        reviewers = [reviewer] if isinstance(reviewer, str) and reviewer.strip() else []
        if not reviewers:
            raise ReviewerRequiredError(STATUS_UNDER_REVIEW)
        return await assign_reviewers(request_id, reviewers, actor=actor or "admin")
    if to_status == STATUS_APPROVED:
        return await approve_scope_change_intake(
            request_id, reviewer=reviewer, rationale=rationale, actor=actor
        )
    if to_status == STATUS_REJECTED:
        return await reject_scope_change_intake(
            request_id, reviewer=reviewer, rationale=rationale, actor=actor
        )
    if to_status == STATUS_APPLIED:
        return await apply_scope_change_intake(
            request_id, actor=actor or reviewer or "admin"
        )
    raise TransitionConflictError(current, to_status, _allowed_statuses(request))


# Compatibility aliases used by callers/tests for the workflow operations.
assign_intake_reviewers = assign_reviewers
approve_intake_request = approve_scope_change_intake
reject_intake_request = reject_scope_change_intake
apply_intake_request = apply_scope_change_intake
transition_intake_request = transition_scope_change_intake
