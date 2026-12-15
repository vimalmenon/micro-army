"""Read-only previews for governed Oracle scope changes."""

import difflib
import hashlib
import json
import logging
import uuid
from datetime import datetime, timezone

import focus_areas
import intent_router
import linear_client
import oracle_scope
import scope_validation
from athena_client import UpstreamError
from clio_client import get_item, put_item
from story_states import IN_FLIGHT_STATES

SCOPE_SIMULATION_APP = "scope-simulation"
logger = logging.getLogger(__name__)


def _now() -> str:
    """Return the current UTC time as an ISO-8601 string."""
    return datetime.now(timezone.utc).isoformat()


def canonical_diff_hash(
    proposed_scope_text: str,
    proposed_in_scope: list[str],
    proposed_out_of_scope: list[str],
    base_version: int,
) -> str:
    payload = {
        "proposed_scope_text": proposed_scope_text,
        "proposed_in_scope": sorted(proposed_in_scope),
        "proposed_out_of_scope": sorted(proposed_out_of_scope),
        "base_version": int(base_version),
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _feature_maps_to_intent_route(feature: str) -> bool:
    """Return True if a feature overlaps a Sophia intent route (re-routed)."""
    lowered_feature = feature.casefold()
    return any(
        route.get("key", "").casefold() in lowered_feature
        or route.get("label", "").casefold() in lowered_feature
        for route in intent_router.INTENT_CATALOG
        if route.get("key") != "general"
    )


def build_simulation_diff(
    current_text: str,
    proposed_text: str,
    current_in: list[str],
    current_out: list[str],
    proposed_in: list[str],
    proposed_out: list[str],
    backlog: list[dict],
    focus_features: dict[str, str | None],
) -> dict:
    """Build a JSON-serializable scope-change preview without I/O."""
    removed_features = scope_validation.compute_removed_features(
        current_in, proposed_in, proposed_out
    )
    stories = []
    orphaned_count = 0
    reclassified_count = 0
    re_routed_count = 0

    for feature in removed_features:
        for story in backlog:
            if story.get("state") not in IN_FLIGHT_STATES:
                continue
            if not scope_validation._story_matches_feature(story, feature):
                continue

            reclassified = any(
                scope_validation._story_matches_feature(story, proposed_feature)
                for proposed_feature in proposed_in
                if proposed_feature not in removed_features
            )
            if reclassified:
                effect = "reclassified"
                reclassified_count += 1
            elif _feature_maps_to_intent_route(feature):
                effect = "re-routed"
                re_routed_count += 1
            else:
                effect = "orphaned"
                orphaned_count += 1

            stories.append(
                {
                    "identifier": story.get("identifier", ""),
                    "title": story.get("title", ""),
                    "state": story.get("state", ""),
                    "feature": feature,
                    "effect": effect,
                }
            )

    return {
        "scope_text_changed": current_text != proposed_text,
        "scope_text_unified": "\n".join(
            difflib.unified_diff(
                current_text.splitlines(),
                proposed_text.splitlines(),
                fromfile="current",
                tofile="proposed",
                lineterm="",
            )
        ),
        "features": {
            "added": [x for x in proposed_in if x not in current_in],
            "removed": [x for x in current_in if x not in proposed_in],
        },
        "stories": stories,
        "orphaned_count": orphaned_count,
        "reclassified_count": reclassified_count,
        "re_routed_count": re_routed_count,
        "focus_areas": [
            {"name": name, "feature": feature, "effect": "defocused"}
            for name, feature in focus_features.items()
            if feature in removed_features
        ],
    }


def _errors_from_conflict(exc: scope_validation.ScopeConflictError) -> list[dict]:
    errors = list(exc.conflicts)
    if not errors:
        errors.append({"message": exc.message})
    return errors


async def simulate_scope_change(
    scope_text: str,
    in_scope: list[str] | None = None,
    out_of_scope: list[str] | None = None,
    requested_by: str = "admin",
) -> dict:
    """Validate and persist a staged, read-only scope simulation."""
    if not isinstance(scope_text, str) or not scope_text.strip():
        raise ValueError("scope_text is required")

    current = await oracle_scope.get_scope()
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

    try:
        validation = await scope_validation.validate_scope_change(
            current["in_scope"], proposed_in, proposed_out
        )
    except scope_validation.ScopeConflictError as exc:
        return {
            "id": "",
            "status": "invalid",
            "requested_by": requested_by,
            "base_version": current["version"],
            "diff": None,
            "errors": _errors_from_conflict(exc),
            "applied_version": None,
            "applied_at": None,
            "audit_ref": None,
        }
    except Exception as exc:
        logger.error("scope simulation validation failed: %s", exc)
        return {
            "id": "",
            "status": "error",
            "requested_by": requested_by,
            "base_version": current["version"],
            "diff": None,
            "errors": [{"message": str(exc)}],
            "applied_version": None,
            "applied_at": None,
            "audit_ref": None,
        }

    try:
        backlog = await linear_client.get_backlog()
    except Exception as exc:
        logger.error("scope simulation could not read the Linear backlog: %s", exc)
        backlog = []

    try:
        focus_state = await focus_areas.list_focus_areas()
    except Exception as exc:
        logger.error("scope simulation could not read focus areas: %s", exc)
        focus_state = {"features": {}}

    diff = build_simulation_diff(
        current["scope_text"],
        scope_text,
        current["in_scope"],
        current["out_of_scope"],
        proposed_in,
        proposed_out,
        backlog,
        focus_state.get("features", {}),
    )
    diff_hash = canonical_diff_hash(
        scope_text, proposed_in, proposed_out, current["version"]
    )

    sim_id = f"sim-{uuid.uuid4().hex[:12]}"
    requested_at = _now()

    await put_item(
        SCOPE_SIMULATION_APP,
        sim_id,
        id=sim_id,
        status="staged",
        requested_by=requested_by,
        requested_at=requested_at,
        base_version=current["version"],
        proposed_scope_text=scope_text,
        proposed_in_scope=proposed_in,
        proposed_out_of_scope=proposed_out,
        diff=diff,
        validation=validation,
        diff_hash=diff_hash,
        applied_version=None,
        applied_at=None,
        audit_ref=None,
    )

    logger.info("scope simulation created: %s", sim_id)

    return {
        "id": sim_id,
        "status": "staged",
        "requested_by": requested_by,
        "requested_at": requested_at,
        "base_version": current["version"],
        "proposed_scope_text": scope_text,
        "proposed_in_scope": proposed_in,
        "proposed_out_of_scope": proposed_out,
        "diff": diff,
        "diff_hash": diff_hash,
        "errors": [],
        "applied_version": None,
        "applied_at": None,
        "audit_ref": None,
    }


async def get_simulation(sim_id: str) -> dict | None:
    """Load a staged or applied scope simulation."""
    item = await get_item(SCOPE_SIMULATION_APP, sim_id)
    if item is None:
        return None

    return {
        "id": item.get("id") or sim_id,
        **{key: value for key, value in item.items() if key not in {"app", "id"}},
    }


async def apply_simulation(sim_id: str, updated_by: str = "admin") -> dict:
    """Apply a staged Oracle scope simulation."""
    sim = await get_simulation(sim_id)

    if sim is None:
        raise UpstreamError("simulation not found")

    if sim["status"] != "staged":
        raise ValueError(f"simulation is {sim['status']}, not staged")

    result = await oracle_scope.set_scope(
        sim["proposed_scope_text"],
        sim["proposed_in_scope"],
        sim["proposed_out_of_scope"],
        updated_by=updated_by,
        expected_version=sim["base_version"],
    )

    audit_ref = f"scope-sim:{sim_id}"
    updated = {
        **sim,
        "status": "applied",
        "applied_version": result["version"],
        "applied_at": _now(),
        "audit_ref": audit_ref,
    }

    await put_item(SCOPE_SIMULATION_APP, sim_id, **updated)

    logger.info("scope simulation applied: %s -> v%s", sim_id, result["version"])
    return updated
