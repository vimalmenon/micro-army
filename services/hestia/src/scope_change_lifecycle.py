"""Persisted lifecycle and append-only decisions for scope change requests."""

import logging
import uuid
from datetime import datetime, timezone

from athena_client import UpstreamError
from clio_client import put_item, query_items
from scope_change_request import CHANGE_REQUESTS_APP, get_change_request
from scope_change_sla import LEGACY_STATUS_MAP, normalize_status, with_sla_clock

logger = logging.getLogger(__name__)

DECISIONS_APP = "scope-change-decisions"
STATUS_DRAFT = "Draft"
STATUS_SUBMITTED = "Submitted"
STATUS_UNDER_REVIEW = "Under Review"
STATUS_APPROVED = "Approved"
STATUS_REJECTED = "Rejected"
STATUS_WITHDRAWN = "Withdrawn"

ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    STATUS_DRAFT: {STATUS_SUBMITTED, STATUS_WITHDRAWN},
    STATUS_SUBMITTED: {
        STATUS_UNDER_REVIEW,
        STATUS_APPROVED,
        STATUS_REJECTED,
        STATUS_WITHDRAWN,
    },
    STATUS_UNDER_REVIEW: {STATUS_APPROVED, STATUS_REJECTED, STATUS_WITHDRAWN},
    STATUS_APPROVED: {STATUS_WITHDRAWN},
    STATUS_REJECTED: set(),
    STATUS_WITHDRAWN: set(),
}
_KNOWN_STATUSES = set(ALLOWED_TRANSITIONS) | set(LEGACY_STATUS_MAP)


class TransitionConflictError(ValueError):
    def __init__(
        self, current_status: str, requested_status: str, allowed_transitions: list[str]
    ):
        self.current_status = current_status
        self.requested_status = requested_status
        self.allowed_transitions = sorted(allowed_transitions)
        allowed = (
            ", ".join(self.allowed_transitions) if self.allowed_transitions else "none"
        )
        super().__init__(
            f"Cannot move {current_status} → {requested_status}. Allowed: {allowed}."
        )

    def to_detail(self) -> dict:
        return {
            "message": str(self),
            "current_status": self.current_status,
            "requested_status": self.requested_status,
            "allowed_transitions": self.allowed_transitions,
        }


class ReviewerRequiredError(ValueError):
    def __init__(self, requested_status: str):
        self.requested_status = requested_status
        super().__init__(
            f"No reviewer assigned. Assign a reviewer before {requested_status.lower()} this request."
        )

    def to_detail(self) -> dict:
        return {
            "message": str(self),
            "error": "reviewer_required",
            "requested_status": self.requested_status,
        }


def allowed_transitions(current_status: str) -> list[str]:
    return sorted(ALLOWED_TRANSITIONS.get(normalize_status(current_status), set()))


def validate_transition(current_status: str, target_status: str) -> list[str]:
    normalized_current = normalize_status(current_status)
    normalized_target = normalize_status(target_status)
    allowed = allowed_transitions(normalized_current)
    if normalized_target not in allowed:
        requested = (
            normalized_target
            if target_status.strip() in _KNOWN_STATUSES
            or target_status.strip().lower() in _KNOWN_STATUSES
            else target_status
        )
        raise TransitionConflictError(normalized_current, requested, allowed)
    return allowed


def build_transition_result(current_status: str, target_status: str) -> dict:
    normalized_current = normalize_status(current_status)
    normalized_target = normalize_status(target_status)
    allowed = validate_transition(current_status, target_status)
    return {
        "valid": True,
        "from_status": normalized_current,
        "to_status": normalized_target,
        "allowed_transitions": allowed,
    }


async def transition_change_request(
    request_id: str,
    to_status: str,
    reviewer: str | None = None,
    rationale: str = "",
) -> dict:
    request = await get_change_request(request_id, include_sla=False)
    if request is None:
        raise UpstreamError("change request not found")

    current = normalize_status(request.get("status", ""))
    target = normalize_status((to_status or "").strip())
    validate_transition(request.get("status", ""), target)

    existing_reviewer = str(request.get("reviewer") or "").strip()
    if target in {STATUS_APPROVED, STATUS_REJECTED} and not existing_reviewer:
        raise ReviewerRequiredError(target)

    assigned_reviewer = existing_reviewer
    if target == STATUS_UNDER_REVIEW and not assigned_reviewer and reviewer:
        assigned_reviewer = reviewer.strip()

    timestamp = datetime.now(timezone.utc).isoformat()
    decision_id = f"{request_id}-{uuid.uuid4().hex[:12]}"
    decision_fields = {
        "request_id": request_id,
        "reviewer": (
            assigned_reviewer
            if target in {STATUS_APPROVED, STATUS_REJECTED}
            else assigned_reviewer
            or str(reviewer or request.get("requested_by") or "admin").strip()
        ),
        "timestamp": timestamp,
        "decision": target,
        "rationale": str(rationale or ""),
        "from_status": current,
        "to_status": target,
    }
    updated_fields = {
        key: value for key, value in request.items() if key not in {"app", "id"}
    }
    updated_fields.update(
        status=target,
        updated_at=timestamp,
        status_changed_at=timestamp,
        reviewer=assigned_reviewer or request.get("reviewer"),
    )
    if target == STATUS_SUBMITTED:
        updated_fields["submitted_at"] = timestamp
    if target == STATUS_UNDER_REVIEW and not request.get("review_started_at"):
        updated_fields["review_started_at"] = timestamp
    if target in {STATUS_APPROVED, STATUS_REJECTED}:
        updated_fields["reviewed_at"] = timestamp
        updated_fields["review_note"] = rationale or request.get("review_note")

    try:
        await put_item(DECISIONS_APP, decision_id, **decision_fields)
        await put_item(CHANGE_REQUESTS_APP, request_id, **updated_fields)
    except Exception as exc:
        logger.error(
            "scope change transition write failed for %s: %s",
            request_id,
            exc,
            exc_info=True,
        )
        return {
            "request": with_sla_clock(request),
            "decision": None,
            "applied": False,
            "error": "Could not persist transition; request state unchanged.",
        }

    decision = {"id": decision_id, **decision_fields}
    updated_request = with_sla_clock({"id": request_id, **updated_fields})
    logger.info("scope change transition applied: %s -> %s", request_id, target)
    return {
        "request": updated_request,
        "decision": decision,
        "applied": True,
        "error": None,
    }


async def list_decision_records(request_id: str) -> list[dict]:
    items = await query_items(DECISIONS_APP, id_prefix=f"{request_id}-")
    records = [
        {
            "id": item.get("id", ""),
            **{key: value for key, value in item.items() if key not in {"app", "id"}},
        }
        for item in items
        if item.get("request_id") == request_id or item.get("request_id") is None
    ]
    records.sort(key=lambda item: item.get("timestamp") or "")
    return records
