"""Governed change requests for the Business Oracle scope."""

import difflib
import logging
import uuid
from datetime import datetime, timezone

from athena_client import UpstreamError
from clio_client import get_item, put_item, query_items
from oracle_scope import SCOPE_APP, SCOPE_ID, get_scope, set_scope

CHANGE_REQUESTS_APP = "scope-change-requests"
logger = logging.getLogger(__name__)


def _now() -> str:
    """Return the current UTC time as an ISO-8601 string."""
    return datetime.now(timezone.utc).isoformat()


def _compute_diff(
    base_text: str,
    base_in: list[str],
    base_out: list[str],
    new_text: str,
    new_in: list[str],
    new_out: list[str],
) -> dict:
    """Compute a preview of the proposed scope changes."""
    return {
        "scope_text": {
            "changed": base_text != new_text,
            "unified": "\n".join(
                difflib.unified_diff(
                    base_text.splitlines(),
                    new_text.splitlines(),
                    fromfile="current",
                    tofile="proposed",
                    lineterm="",
                )
            ),
        },
        "in_scope": {
            "added": [x for x in new_in if x not in base_in],
            "removed": [x for x in base_in if x not in new_in],
        },
        "out_of_scope": {
            "added": [x for x in new_out if x not in base_out],
            "removed": [x for x in base_out if x not in new_out],
        },
    }


async def create_change_request(
    proposed_scope_text: str,
    in_scope: list[str] | None = None,
    out_of_scope: list[str] | None = None,
    requested_by: str = "admin",
    note: str = "",
) -> dict:
    """Create and persist a pending Oracle scope change request."""
    if not isinstance(proposed_scope_text, str) or not proposed_scope_text.strip():
        raise ValueError("proposed_scope_text is required")

    current = await get_scope()
    proposed_in = (
        list(current["in_scope"])
        if in_scope is None
        else [value for value in in_scope if isinstance(value, str)]
    )
    proposed_out = (
        list(current["out_of_scope"])
        if out_of_scope is None
        else [value for value in out_of_scope if isinstance(value, str)]
    )

    request_id = f"scr-{uuid.uuid4().hex[:12]}"
    doc = {
        "id": request_id,
        "status": "pending",
        "requested_by": requested_by,
        "requested_at": _now(),
        "note": note,
        "base_version": current["version"],
        "proposed_scope_text": proposed_scope_text,
        "proposed_in_scope": proposed_in,
        "proposed_out_of_scope": proposed_out,
        "diff": _compute_diff(
            current["scope_text"],
            current["in_scope"],
            current["out_of_scope"],
            proposed_scope_text,
            proposed_in,
            proposed_out,
        ),
        "reviewer": None,
        "reviewed_at": None,
        "review_note": None,
        "applied_version": None,
    }
    await put_item(CHANGE_REQUESTS_APP, request_id, **doc)
    return doc


async def list_change_requests(status: str | None = None) -> list[dict]:
    """List Oracle scope change requests, optionally filtered by status."""
    requests = [
        {
            "id": item.get("id"),
            **{key: value for key, value in item.items() if key not in {"app", "id"}},
        }
        for item in await query_items(CHANGE_REQUESTS_APP)
    ]
    if status is not None:
        requests = [request for request in requests if request.get("status") == status]
    return requests


async def get_change_request(request_id: str) -> dict | None:
    """Load an Oracle scope change request by ID."""
    item = await get_item(CHANGE_REQUESTS_APP, request_id)
    if item is None:
        return None
    return {
        "id": item.get("id"),
        **{key: value for key, value in item.items() if key not in {"app", "id"}},
    }


async def approve_change_request(
    request_id: str,
    reviewer: str = "admin",
    note: str | None = None,
) -> dict:
    """Approve a pending request and apply its scope change."""
    request = await get_change_request(request_id)
    if request is None:
        raise UpstreamError("change request not found")
    if request["status"] != "pending":
        raise ValueError(f"change request is {request['status']}, not pending")

    result = await set_scope(
        request["proposed_scope_text"],
        request["proposed_in_scope"],
        request["proposed_out_of_scope"],
        updated_by=reviewer,
        expected_version=request["base_version"],
        reason=request.get("note") or "",
    )

    request.update(
        status="approved",
        reviewer=reviewer,
        reviewed_at=_now(),
        review_note=note,
        applied_version=result["version"],
    )
    await put_item(CHANGE_REQUESTS_APP, request_id, **request)
    return request


async def reject_change_request(
    request_id: str,
    reviewer: str = "admin",
    note: str | None = None,
) -> dict:
    """Reject a pending Oracle scope change request."""
    request = await get_change_request(request_id)
    if request is None:
        raise UpstreamError("change request not found")
    if request["status"] != "pending":
        raise ValueError(f"change request is {request['status']}, not pending")

    request.update(
        status="rejected",
        reviewer=reviewer,
        reviewed_at=_now(),
        review_note=note,
    )
    await put_item(CHANGE_REQUESTS_APP, request_id, **request)
    return request
