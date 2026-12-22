"""Audit log for Business Oracle scope changes and duplicate flag decisions."""

import logging
import uuid
from datetime import datetime, timezone

from clio_client import put_item, query_items

logger = logging.getLogger(__name__)

SCOPE_AUDIT_APP = "scope-audit-log"
ALLOCATION_AUDIT_APP = "scope-allocation-audit"
PROFILE_AUDIT_APP = "scope-profile-audit"
APPROVAL_AUDIT_APP = "scope-approval-audit"
PARAMETER_AUDIT_APP = "parameter-audit"
PARAMETER_REVIEW_APP = "parameter-review-audit"


def _now() -> str:
    """Return the current UTC time as an ISO-8601 string."""
    return datetime.now(timezone.utc).isoformat()


def _diff_lists(old: list[str], new: list[str]) -> dict:
    return {
        "added": [x for x in new if x not in old],
        "removed": [x for x in old if x not in new],
    }


async def record_scope_change(
    *,
    actor: str,
    reason: str,
    from_version: int,
    to_version: int,
    old_scope_text: str,
    new_scope_text: str,
    old_in_scope: list[str],
    new_in_scope: list[str],
    old_out_of_scope: list[str],
    new_out_of_scope: list[str],
    action: str = "update",
    profile: str | None = None,
) -> dict:
    event_id = f"audit-{uuid.uuid4().hex[:12]}"
    doc = {
        "id": event_id,
        "event_type": "scope_change",
        "actor": actor,
        "action": action,
        "reason": reason,
        "from_version": int(from_version),
        "to_version": int(to_version),
        "changed_at": _now(),
        "scope_text_changed": old_scope_text != new_scope_text,
        "in_scope": _diff_lists(old_in_scope, new_in_scope),
        "out_of_scope": _diff_lists(old_out_of_scope, new_out_of_scope),
    }
    if profile is not None:
        doc["profile"] = profile
    await put_item(SCOPE_AUDIT_APP, event_id, **doc)
    logger.info(
        "scope change audited: %s (v%s -> v%s by %s)",
        event_id,
        from_version,
        to_version,
        actor,
    )
    return doc


async def record_duplicate_flag_resolution(
    *,
    actor: str,
    request_id: str,
    candidate_request_id: str,
    decision: str,
    reason: str = "",
    merged_into: str | None = None,
) -> dict:
    event_id = f"dup-{uuid.uuid4().hex[:12]}"
    doc = {
        "id": event_id,
        "event_type": "duplicate_flag_resolution",
        "action": decision,
        "actor": actor,
        "reason": reason,
        "request_id": request_id,
        "candidate_request_id": candidate_request_id,
        "decision": decision,
        "merged_into": merged_into,
        "from_version": 0,
        "to_version": 0,
        "changed_at": _now(),
        "scope_text_changed": False,
        "in_scope": {"added": [], "removed": []},
        "out_of_scope": {"added": [], "removed": []},
    }
    await put_item(SCOPE_AUDIT_APP, event_id, **doc)
    logger.info(
        "duplicate flag resolution audited: %s (%s %s/%s by %s)",
        event_id,
        decision,
        request_id,
        candidate_request_id,
        actor,
    )
    return doc


async def record_allocation_change(
    *,
    actor: str,
    old_allocations: dict,
    new_allocations: dict,
) -> dict:
    event_id = f"alloc-{uuid.uuid4().hex[:12]}"
    doc = {
        "id": event_id,
        "actor": actor,
        "changed_at": _now(),
        "old_allocations": old_allocations,
        "new_allocations": new_allocations,
    }
    await put_item(ALLOCATION_AUDIT_APP, event_id, **doc)
    logger.info("allocation change audited: %s by %s", event_id, actor)
    return doc


async def record_profile_change(
    *,
    actor: str,
    action: str,
    profile: str,
    source_profile_id: str | None = None,
    from_version: int = 0,
    to_version: int = 0,
    reason: str = "",
) -> dict:
    event_id = f"profile-{uuid.uuid4().hex[:12]}"
    doc = {
        "id": event_id,
        "actor": actor,
        "action": action,
        "profile": profile,
        "source_profile_id": source_profile_id,
        "from_version": int(from_version or 0),
        "to_version": int(to_version or 0),
        "reason": str(reason or ""),
        "changed_at": _now(),
    }
    await put_item(PROFILE_AUDIT_APP, event_id, **doc)
    logger.info("profile change audited: %s (%s by %s)", event_id, action, actor)
    return doc


async def record_focus_change(
    *,
    actor: str,
    action: str,
    profile: str,
    version: int = 0,
    focuses: list[str] | None = None,
    active: str | None = None,
    reason: str = "",
    source_profile_id: str | None = None,
) -> dict:
    event_id = f"focus-{uuid.uuid4().hex[:12]}"
    doc = {
        "id": event_id,
        "actor": actor,
        "action": action,
        "profile": profile,
        "source_profile_id": source_profile_id,
        "version": int(version),
        "focuses": [f for f in focuses or [] if isinstance(f, str)],
        "active": active if isinstance(active, str) else None,
        "reason": str(reason or ""),
        "changed_at": _now(),
    }
    await put_item(PROFILE_AUDIT_APP, event_id, **doc)
    logger.info(
        "focus change audited: %s (%s for %s by %s)", event_id, action, profile, actor
    )
    return doc


async def record_parameter_change(
    *,
    actor: str,
    key: str,
    old_value: str,
    new_value: str,
    from_version: int,
    to_version: int,
    action: str = "update",
) -> dict:
    event_id = f"param-{uuid.uuid4().hex[:12]}"
    doc = {
        "id": event_id,
        "actor": actor,
        "action": action,
        "key": key,
        "old_value": old_value,
        "new_value": new_value,
        "from_version": int(from_version),
        "to_version": int(to_version),
        "changed_at": _now(),
    }
    await put_item(PARAMETER_AUDIT_APP, event_id, **doc)
    logger.info(
        "parameter change audited: %s (%s v%s -> v%s by %s)",
        event_id,
        key,
        from_version,
        to_version,
        actor,
    )
    return doc


async def record_parameter_review(
    *,
    actor: str,
    no_op: bool,
    fingerprint: str,
    proposals: list[dict],
) -> dict:
    """Record a daily Oracle parameter-review run (including no-op runs)."""
    event_id = f"preview-{uuid.uuid4().hex[:12]}"
    doc = {
        "id": event_id,
        "actor": actor,
        "action": "review",
        "no_op": no_op,
        "fingerprint": fingerprint,
        "proposals": proposals,
        "changed_at": _now(),
    }
    await put_item(PARAMETER_REVIEW_APP, event_id, **doc)
    logger.info(
        "parameter review audited: %s (no_op=%s by %s)",
        event_id,
        no_op,
        actor,
    )
    return doc


async def list_audit_events(limit: int = 50, profile: str | None = None) -> list[dict]:
    items = await query_items(SCOPE_AUDIT_APP)
    events = [
        {
            "id": item.get("id"),
            **{k: v for k, v in item.items() if k not in {"app", "id"}},
        }
        for item in items
    ]
    if profile is not None:
        wanted = profile.strip().lower()
        events = [
            event
            for event in events
            if (event.get("profile") or "").strip().lower() == wanted
        ]
    events.sort(key=lambda item: item.get("changed_at") or "", reverse=True)
    return events[:limit]


async def list_profile_audit_events(limit: int = 200) -> list[dict]:
    items = await query_items(PROFILE_AUDIT_APP)
    events = [
        {
            "id": item.get("id"),
            **{k: v for k, v in item.items() if k not in {"app", "id"}},
        }
        for item in items
    ]
    events.sort(key=lambda item: item.get("changed_at") or "", reverse=True)
    return events[:limit]


async def list_approval_audit_events(limit: int = 200) -> list[dict]:
    items = await query_items(APPROVAL_AUDIT_APP)
    events = [
        {
            "id": item.get("id"),
            **{k: v for k, v in item.items() if k not in {"app", "id"}},
        }
        for item in items
    ]
    events.sort(
        key=lambda item: item.get("approved_at") or item.get("rejected_at") or "",
        reverse=True,
    )
    return events[:limit]
