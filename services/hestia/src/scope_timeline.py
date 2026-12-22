"""Aggregate per-profile change history from profile, scope, and approval audit stores."""

import logging

import scope_change_request
import scope_profiles
from athena_client import UpstreamError
from scope_audit import (
    list_approval_audit_events,
    list_audit_events,
    list_profile_audit_events,
)

logger = logging.getLogger(__name__)

KIND_MAP = {
    "clone": "creation",
    "create": "creation",
    "delete": "edit",
    "edit": "edit",
    "update": "edit",
    "activate": "activation",
    "rollback": "rollback",
    "approval": "approval",
    "approve": "approval",
    "apply": "approval",
    "focus_migrate": "creation",
    "focus_derive": "edit",
    "focus_add": "edit",
    "focus_edit": "edit",
    "focus_update": "edit",
    "focus_activate": "activation",
    "focus_set": "activation",
    "focus_clear": "edit",
    "focus_delete": "edit",
}


async def build_profile_timeline(name: str, limit: int = 50) -> dict:
    try:
        active = await scope_profiles.get_active_profile()
    except Exception as exc:
        logger.warning("active scope profile lookup failed: %s", exc)
        active = None

    profile_events = await list_profile_audit_events()
    scope_events = await list_audit_events(limit=200)
    try:
        approval_events = await list_approval_audit_events()
    except UpstreamError as exc:
        logger.warning("approval audit lookup failed: %s", exc)
        approval_events = []
    try:
        change_requests = await scope_change_request.list_change_requests()
    except Exception as exc:
        logger.warning("change request lookup failed: %s", exc)
        change_requests = []

    items = []

    def add_item(**values):
        items.append(values)

    for item in profile_events:
        if item.get("profile") != name:
            continue
        action = item.get("action") or "edit"
        from_version = int(item.get("from_version") or 0)
        to_version = int(item.get("to_version") or 0)
        summary = {
            "clone": (
                f"Cloned from {item.get('source_profile_id')}"
                if item.get("source_profile_id")
                else "Profile cloned"
            ),
            "edit": (
                f"Profile scope edited (v{from_version} → v{to_version})"
                if to_version
                else "Profile scope edited"
            ),
            "create": "Profile created",
            "delete": "Profile deleted",
            "activate": "Profile activated",
            "rollback": "Profile scope rolled back",
            "approval": "Scope change approved",
            "focus_migrate": "Focus areas migrated to profile-keyed store",
            "focus_derive": "Focus areas derived from business intent",
            "focus_add": "Focus area added",
            "focus_edit": "Focus areas edited",
            "focus_update": "Focus areas edited",
            "focus_activate": "Focus area activated",
            "focus_set": "Focus area activated",
            "focus_clear": "Active focus cleared",
            "focus_delete": "Focus area deleted",
        }.get(action, action.replace("_", " ").capitalize())
        add_item(
            id=item.get("id") or f"profile-{item.get('changed_at', '')}",
            profile=name,
            action=action,
            kind=KIND_MAP.get(action, "edit"),
            actor=item.get("actor") or "admin",
            timestamp=item.get("changed_at"),
            summary=summary,
            reason=item.get("reason") or "",
            from_version=from_version,
            to_version=to_version,
            scope_text_changed=bool(item.get("scope_text_changed", False)),
            audit_ref=item.get("audit_ref") or None,
        )

    for item in scope_events:
        from_version = int(item.get("from_version") or 0)
        to_version = int(item.get("to_version") or 0)
        if item.get("actor") == f"activate:{name}":
            add_item(
                id=f"scope:{item.get('id')}",
                profile=name,
                action="activate",
                kind="activation",
                actor=item.get("actor"),
                timestamp=item.get("changed_at"),
                summary=f"Activated profile (scope v{from_version} → v{to_version})",
                reason=item.get("reason") or "",
                from_version=from_version,
                to_version=to_version,
                scope_text_changed=bool(item.get("scope_text_changed", False)),
                audit_ref=item.get("id"),
            )
        elif item.get("action") == "rollback" and (
            item.get("profile") == name
            or (name == active and item.get("profile") is None)
        ):
            add_item(
                id=f"scope:{item.get('id')}",
                profile=name,
                action="rollback",
                kind="rollback",
                actor=item.get("actor") or "admin",
                timestamp=item.get("changed_at"),
                summary=f"Rolled back (scope v{from_version} → v{to_version})",
                reason=item.get("reason") or "",
                from_version=from_version,
                to_version=to_version,
                scope_text_changed=bool(item.get("scope_text_changed", False)),
                audit_ref=item.get("id"),
            )
        elif item.get("profile") == name:
            action = item.get("action") or "update"
            add_item(
                id=f"scope:{item.get('id')}",
                profile=name,
                action=action,
                kind=KIND_MAP.get(action, "edit"),
                actor=item.get("actor") or "admin",
                timestamp=item.get("changed_at"),
                summary=action.capitalize(),
                reason=item.get("reason") or "",
                from_version=from_version,
                to_version=to_version,
                scope_text_changed=bool(item.get("scope_text_changed", False)),
                audit_ref=item.get("id"),
            )

    if name == active:
        for item in approval_events:
            add_item(
                id=f"approval:{item.get('id')}",
                profile=name,
                action="approval",
                kind="approval",
                actor=item.get("approver") or "admin",
                timestamp=item.get("approved_at") or item.get("rejected_at"),
                summary=f"Simulation {item.get('decision') or 'decision'}: {item.get('id')}",
                reason=item.get("reason") or "",
                from_version=0,
                to_version=int(item.get("applied_version") or 0),
                scope_text_changed=False,
                audit_ref=item.get("audit_ref") or item.get("id"),
            )
        for request in change_requests:
            if request.get("status") not in {"approved", "rejected"}:
                continue
            add_item(
                id=f"change-request:{request.get('id')}",
                profile=name,
                action="approval",
                kind="approval",
                actor=request.get("reviewer") or "admin",
                timestamp=request.get("reviewed_at"),
                summary=f"Change request {request.get('status')}: {request.get('id')}",
                reason=request.get("review_note") or request.get("note") or "",
                from_version=int(request.get("base_version") or 0),
                to_version=int(request.get("applied_version") or 0),
                scope_text_changed=False,
                audit_ref=request.get("id"),
            )

    items.sort(key=lambda item: (item.get("timestamp") or "", item["id"]), reverse=True)
    deduped = []
    seen = set()
    for item in items:
        if item["id"] in seen:
            continue
        seen.add(item["id"])
        deduped.append(item)
    return {
        "profile": name,
        "items": deduped[:limit],
        "audit_url": "/api/v1/oracle/scope/audit",
    }
