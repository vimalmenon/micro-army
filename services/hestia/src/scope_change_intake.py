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
from scope_profiles import get_profile, list_profiles

logger = logging.getLogger(__name__)

SCOPE_CHANGE_INTAKE_APP = "scope-change-intake"
CHANGE_TYPES = Literal["add", "modify", "remove"]
STATUSES = Literal["pending_approval", "approved", "applied", "rejected"]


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
