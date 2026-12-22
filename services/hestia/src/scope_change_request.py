"""Governed change requests for the Business Oracle scope."""

import asyncio
import difflib
import logging
import uuid
from datetime import datetime, timezone

import scope_validation
from agent_outcomes import SIGNAL_ACCEPTED, SIGNAL_REJECTED
from agent_outcomes import record_feedback_outcome as record_outcome
from athena_client import UpstreamError
from clio_client import get_item, put_item, query_items
from fail_soft import fail_soft_call
from oracle_scope import SCOPE_APP, SCOPE_ID, get_scope, set_scope
from scope_change_conflicts import detect_scope_change_conflicts
from scope_change_sla import with_sla_clock
from scope_profiles import ALLOCATION_NAMES, DEFAULT_ALLOCATIONS, get_stored_allocations
from story_states import IN_FLIGHT_STATES, normalize_state
from title_prefix import parse_profile_tag

CHANGE_REQUESTS_APP = "scope-change-requests"
logger = logging.getLogger(__name__)

# Lazy module references for the impact preview (deferred to avoid circular imports).
get_backlog = None
feature_classifier = None
intent_router = None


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


async def _detect_intake_conflicts(
    current: dict,
    proposed_scope_text: str,
    proposed_in: list[str],
    proposed_out: list[str],
) -> dict:
    """Load open requests and active stories for fail-soft intake detection."""
    global get_backlog
    if get_backlog is None:
        from issue_client import get_backlog as loaded_get_backlog

        get_backlog = loaded_get_backlog

    try:
        open_requests = await asyncio.wait_for(list_change_requests(), timeout=2.0)
    except Exception as exc:
        logger.error("scope request intake could not read open requests: %s", exc)
        open_requests = []

    try:
        backlog = await asyncio.wait_for(get_backlog(), timeout=2.0)
    except Exception as exc:
        logger.error("scope request intake could not read active stories: %s", exc)
        backlog = []

    return detect_scope_change_conflicts(
        proposed_scope_text,
        proposed_in,
        proposed_out,
        current,
        open_requests,
        backlog,
    )


async def create_change_request(
    proposed_scope_text: str,
    in_scope: list[str] | None = None,
    out_of_scope: list[str] | None = None,
    requested_by: str = "admin",
    note: str = "",
    reviewer: str | None = None,
) -> dict:
    """Create and persist a draft Oracle scope change request."""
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

    now = _now()
    intake = await _detect_intake_conflicts(
        current, proposed_scope_text, proposed_in, proposed_out
    )
    doc = {
        "id": (request_id := f"scr-{uuid.uuid4().hex[:12]}"),
        "status": "Draft",
        "requested_by": requested_by,
        "requested_at": now,
        "created_at": now,
        "updated_at": now,
        "status_changed_at": now,
        "submitted_at": None,
        "review_started_at": None,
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
        "reviewer": (
            reviewer.strip() if isinstance(reviewer, str) and reviewer.strip() else None
        ),
        "reviewed_at": None,
        "review_note": None,
        "applied_version": None,
        "duplicate_candidates": intake["duplicate_candidates"],
        "conflicts": intake["conflicts"],
    }
    await put_item(CHANGE_REQUESTS_APP, request_id, **doc)
    return with_sla_clock(doc)


async def list_change_requests(
    status: str | None = None, overdue: bool | None = None
) -> list[dict]:
    """List Oracle scope change requests, optionally filtered by status and SLA."""
    requests = [
        {
            "id": item.get("id"),
            **{key: value for key, value in item.items() if key not in {"app", "id"}},
        }
        for item in await query_items(CHANGE_REQUESTS_APP)
    ]
    if status is not None:
        requests = [request for request in requests if request.get("status") == status]
    now = datetime.now(timezone.utc)
    requests = [with_sla_clock(request, now) for request in requests]
    if overdue is not None:
        requests = [request for request in requests if request["overdue"] == overdue]
    return requests


async def get_change_request(
    request_id: str, *, include_sla: bool = True
) -> dict | None:
    """Load a request by ID, without computed fields when preparing a write."""
    item = await get_item(CHANGE_REQUESTS_APP, request_id)
    if item is None:
        return None
    request = {
        "id": item.get("id"),
        **{key: value for key, value in item.items() if key not in {"app", "id"}},
    }
    return with_sla_clock(request) if include_sla else request


async def approve_change_request(
    request_id: str,
    reviewer: str = "admin",
    note: str | None = None,
) -> dict:
    """Approve a pending request and apply its scope change."""
    request = await get_change_request(request_id, include_sla=False)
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

    reviewed_at = _now()
    request.update(
        status="approved",
        reviewer=reviewer,
        reviewed_at=reviewed_at,
        status_changed_at=reviewed_at,
        submitted_at=(
            request.get("submitted_at")
            or request.get("requested_at")
            or request.get("created_at")
        ),
        review_note=note,
        applied_version=result["version"],
    )
    await put_item(CHANGE_REQUESTS_APP, request_id, **request)
    await fail_soft_call(
        record_outcome,
        "oracle",
        request_id,
        SIGNAL_ACCEPTED,
        f"{reviewer}: {note or request['proposed_scope_text']}",
        message=f"could not record agent outcome for {request_id}",
        level=logging.WARNING,
    )
    return with_sla_clock(request)


async def reject_change_request(
    request_id: str,
    reviewer: str = "admin",
    note: str | None = None,
) -> dict:
    """Reject a pending Oracle scope change request."""
    request = await get_change_request(request_id, include_sla=False)
    if request is None:
        raise UpstreamError("change request not found")
    if request["status"] != "pending":
        raise ValueError(f"change request is {request['status']}, not pending")

    reviewed_at = _now()
    request.update(
        status="rejected",
        reviewer=reviewer,
        reviewed_at=reviewed_at,
        status_changed_at=reviewed_at,
        submitted_at=(
            request.get("submitted_at")
            or request.get("requested_at")
            or request.get("created_at")
        ),
        review_note=note,
    )
    await put_item(CHANGE_REQUESTS_APP, request_id, **request)
    await fail_soft_call(
        record_outcome,
        "oracle",
        request_id,
        SIGNAL_REJECTED,
        f"{reviewer}: {note}" if note else reviewer,
        message=f"could not record agent outcome for {request_id}",
        level=logging.WARNING,
    )
    return with_sla_clock(request)


def build_scope_impact_analysis(
    backlog: list[dict],
    current: dict,
    proposed_in: list[str],
    proposed_out: list[str],
    allocations: dict,
) -> dict:
    """Simulate allocation, active-sprint, and warning impact of a scope change."""
    removed = scope_validation.compute_removed_features(
        current["in_scope"], proposed_in, proposed_out
    )
    parent_ids = {
        story.get("parent")
        for story in backlog
        if isinstance(story, dict) and story.get("parent")
    }
    active: list[dict] = []
    for story in backlog:
        if not isinstance(story, dict):
            continue
        identifier = story.get("identifier")
        if (
            not isinstance(identifier, str)
            or not identifier
            or identifier in parent_ids
        ):
            continue
        if normalize_state(story.get("state")) in IN_FLIGHT_STATES:
            active.append(story)

    counts = {name: 0 for name in ALLOCATION_NAMES}
    untagged_count = 0
    affected_counts = {name: 0 for name in ALLOCATION_NAMES}
    affected_untagged = 0
    affected_story_ids: list[str] = []
    seen_affected: set[str] = set()
    states: dict[str, int] = {}
    feature_story_ids: dict[str, list[str]] = {feature: [] for feature in removed}

    for story in active:
        identifier = story.get("identifier")
        state = normalize_state(story.get("state"))
        states[state] = states.get(state, 0) + 1
        profile = parse_profile_tag(story.get("title") or "")
        if profile in counts:
            counts[profile] += 1
        else:
            untagged_count += 1

        matched_features = [
            feature
            for feature in removed
            if scope_validation._story_matches_feature(story, feature)
        ]
        if not matched_features:
            continue
        if profile in affected_counts:
            affected_counts[profile] += 1
        else:
            affected_untagged += 1
        if identifier not in seen_affected:
            seen_affected.add(identifier)
            affected_story_ids.append(identifier)
        for feature in matched_features:
            feature_story_ids[feature].append(identifier)

    total_active = len(active)
    affected_total = len(affected_story_ids)
    projected_total = max(0, total_active - affected_total)
    profiles = []
    warnings: list[dict] = []

    for name in ALLOCATION_NAMES:
        target_pct = int(allocations.get(name, 0))
        current_count = counts[name]
        affected_count = affected_counts[name]
        projected_count = max(0, current_count - affected_count)
        current_pct = (
            round(current_count * 100 / total_active, 1) if total_active else 0.0
        )
        projected_pct = (
            round(projected_count * 100 / projected_total, 1)
            if projected_total
            else 0.0
        )
        over_allocated = projected_count > 0 and projected_pct > target_pct
        profiles.append(
            {
                "name": name,
                "target_pct": target_pct,
                "current_count": current_count,
                "current_pct": current_pct,
                "affected_count": affected_count,
                "projected_count": projected_count,
                "projected_pct": projected_pct,
                "delta_pct": round(projected_pct - current_pct, 1),
                "over_allocated": over_allocated,
            }
        )
        if over_allocated:
            warnings.append(
                {
                    "kind": "over_allocation",
                    "profile": name,
                    "feature": None,
                    "story_ids": [],
                    "target_pct": target_pct,
                    "projected_pct": projected_pct,
                    "message": (
                        f"Profile '{name}' projected active share {projected_pct}% "
                        f"exceeds its {target_pct}% PO allocation target."
                    ),
                }
            )

    for feature in removed:
        story_ids = feature_story_ids.get(feature) or []
        if not story_ids:
            continue
        warnings.append(
            {
                "kind": "active_sprint_conflict",
                "profile": None,
                "feature": feature,
                "story_ids": story_ids,
                "target_pct": None,
                "projected_pct": None,
                "message": (
                    f"Removing feature '{feature}' would affect {len(story_ids)} "
                    f"active sprint {'story' if len(story_ids) == 1 else 'stories'}: "
                    f"{', '.join(story_ids)}."
                ),
            }
        )

    return {
        "allocation_impact": {
            "total_active_stories": total_active,
            "untagged_active_count": untagged_count,
            "projected_active_stories": projected_total,
            "untagged_projected_count": max(0, untagged_count - affected_untagged),
            "profiles": profiles,
        },
        "active_sprint": {
            "total_stories": total_active,
            "affected_count": affected_total,
            "affected_story_ids": affected_story_ids,
            "remaining_capacity": projected_total,
            "capacity_after_pct": (
                round(projected_total * 100 / total_active, 1) if total_active else 0.0
            ),
            "states": dict(sorted(states.items())),
        },
        "warnings": warnings,
    }


async def _load_impact_allocations() -> dict:
    try:
        stored = await asyncio.wait_for(get_stored_allocations(), timeout=1.0)
    except Exception as exc:
        logger.error("impact preview could not read PO allocations: %s", exc)
        return dict(DEFAULT_ALLOCATIONS)
    if not isinstance(stored, dict):
        return dict(DEFAULT_ALLOCATIONS)
    return {
        name: int(stored.get(name, DEFAULT_ALLOCATIONS[name]))
        for name in ALLOCATION_NAMES
    }


async def build_impact_preview(
    request_id: str,
    current: dict,
    proposed_text: str,
    proposed_in: list[str],
    proposed_out: list[str],
) -> dict:
    """Build a read-only blast-radius preview for a proposed scope change.

    Enumerates the feature-progress rollups, Sophia intent routes, and
    downstream scope consumers affected by the change — without mutating the
    request or the live scope. Every optional upstream read (Linear backlog,
    feature rollup, intent catalog) is fail-soft.
    """
    global feature_classifier, get_backlog, intent_router

    if feature_classifier is None:
        import feature_classifier as loaded_feature_classifier

        feature_classifier = loaded_feature_classifier
    if intent_router is None:
        try:
            import intent_router as loaded_intent_router

            intent_router = loaded_intent_router
        except Exception as exc:
            logger.error("impact preview could not read intent router: %s", exc)
            intent_router = None
    if get_backlog is None:
        from issue_client import get_backlog as loaded_get_backlog

        get_backlog = loaded_get_backlog

    removed = scope_validation.compute_removed_features(
        current["in_scope"], proposed_in, proposed_out
    )
    added = [feature for feature in proposed_in if feature not in current["in_scope"]]

    backlog_available = True
    try:
        backlog = await get_backlog()
    except Exception as exc:
        logger.error("impact preview could not read the Linear backlog: %s", exc)
        backlog = []
        backlog_available = False

    if backlog_available:
        allocations = await _load_impact_allocations()
        impact = build_scope_impact_analysis(
            backlog, current, proposed_in, proposed_out, allocations
        )
    else:
        impact = {"allocation_impact": None, "active_sprint": None, "warnings": []}

    try:
        story_rollup = await feature_classifier.rollup_story_features()
    except Exception as exc:
        logger.error("impact preview could not compute feature rollup: %s", exc)
        story_rollup = None

    rollups = []
    for feature in removed:
        canonical = feature_classifier.match_feature(feature) or feature
        matching_stories = [
            story
            for story in backlog
            if story.get("state")
            in scope_validation.IN_FLIGHT_STATES | scope_validation.ARCHIVED_STATES
            and scope_validation._story_matches_feature(story, feature)
        ]
        story_ids = [
            story.get("identifier")
            for story in matching_stories
            if story.get("identifier") is not None
        ]
        progress = next(
            (
                item
                for item in (story_rollup or {}).get("features", [])
                if item.get("feature") == canonical
            ),
            {},
        )
        rollups.append(
            {
                "feature": canonical,
                "done": progress.get("done", 0),
                "total": progress.get("total", 0),
                "affected_story_ids": story_ids,
                "effect": "removed_from_scope",
            }
        )

    rollups.extend(
        {
            "feature": feature_classifier.match_feature(feature) or feature,
            "done": 0,
            "total": 0,
            "affected_story_ids": [],
            "effect": "added_to_scope",
        }
        for feature in added
    )

    scope_text_changed = proposed_text != current["scope_text"]
    changed_features = [feature.casefold() for feature in removed + added]
    routes = []

    catalog = intent_router.INTENT_CATALOG if intent_router else []
    for route in catalog:
        if route.get("key") == "general":
            continue

        route_key = route.get("key", "")
        route_label = route.get("label", "")
        feature_match = any(
            route_key.casefold() in feature or route_label.casefold() in feature
            for feature in changed_features
        )
        scope_match = route_key in {"oracle", "focus"} and scope_text_changed
        affected = feature_match or scope_match

        if feature_match:
            reason = "route key or label overlaps a changed feature"
        elif scope_match:
            reason = "route consumes the changed Oracle scope"
        else:
            reason = ""

        routes.append(
            {
                "key": route_key,
                "label": route_label,
                "affected": affected,
                "reason": reason,
            }
        )

    list_change = (
        current["in_scope"] != proposed_in or current["out_of_scope"] != proposed_out
    )
    downstream_consumers = [
        {
            "name": "Oracle decision prompts",
            "affected": scope_text_changed,
            "reason": "scope text changed" if scope_text_changed else "",
        },
        {
            "name": "Oracle focus summary",
            "affected": scope_text_changed,
            "reason": "scope text changed" if scope_text_changed else "",
        },
        {
            "name": "Oracle<->PO sync cycle",
            "affected": scope_text_changed,
            "reason": "scope text changed" if scope_text_changed else "",
        },
        {
            "name": "Scope drift check",
            "affected": list_change,
            "reason": (
                "in-scope or out-of-scope entries changed" if list_change else ""
            ),
        },
        {
            "name": "Feature progress rollup",
            "affected": list_change,
            "reason": (
                "in-scope or out-of-scope entries changed" if list_change else ""
            ),
        },
        {
            "name": "PO scope rollup (burn-down)",
            "affected": scope_text_changed,
            "reason": "scope text changed" if scope_text_changed else "",
        },
    ]

    return {
        "request_id": request_id,
        "base_version": current["version"],
        "rollups": rollups,
        "intent_routes": routes,
        "downstream_consumers": downstream_consumers,
        "allocation_impact": impact["allocation_impact"],
        "active_sprint": impact["active_sprint"],
        "warnings": impact["warnings"],
        "computed_at": _now(),
    }


async def preview_change_request_impact(request_id: str) -> dict:
    """Build a read-only preview that never mutates the request or scope."""
    request = await get_change_request(request_id)
    if request is None:
        raise UpstreamError("change request not found")
    if request["status"] not in {"pending", "Draft", "Submitted", "Under Review"}:
        raise ValueError(f"change request is {request['status']}, not active")

    current = await get_scope()
    return await build_impact_preview(
        request_id=request_id,
        current=current,
        proposed_text=request["proposed_scope_text"],
        proposed_in=request["proposed_in_scope"],
        proposed_out=request["proposed_out_of_scope"],
    )
