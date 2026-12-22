"""Health validation for Oracle scope profile references.

Scope profile ``in_scope`` and ``out_of_scope`` entries may reference catalog
targets using an explicit prefix: ``focus:<name>`` (a focus area),
``route:<path>`` (a frontend route or API endpoint), or ``param:<key>`` (an
Oracle runtime parameter). Bare ``/path`` entries are also treated as route
references. A profile is unhealthy when one of its references points at a
deleted focus area, a retired/unreachable route, or an inactive parameter.
"""

import logging
from datetime import datetime, timezone

import feature_catalog
import focus_areas
import oracle_parameters
import scope_profiles
from feature_classifier import CANONICAL_FEATURES

logger = logging.getLogger(__name__)

_FOCUS = "focus"
_ROUTE = "route"
_PARAM = "param"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _live_routes() -> set[str]:
    routes = {
        route for group in feature_catalog.FEATURE_ROUTES.values() for route in group
    }
    for group in feature_catalog.FEATURE_API_ENDPOINTS.values():
        for endpoint in group:
            routes.add(endpoint)
            parts = endpoint.split(maxsplit=1)
            if len(parts) == 2:
                routes.add(parts[1])
                routes.add(parts[1].split("?", 1)[0])
    return routes


def _reference(entry: str) -> tuple[str, str] | None:
    text = entry.strip()
    if not text:
        return None
    if text.startswith("/"):
        return _ROUTE, text

    prefix, separator, target = text.partition(":")
    if not separator:
        return None
    return prefix.strip().casefold(), target.strip()


def _focus_catalog(state: dict | None, profile: str) -> tuple[set[str], dict[str, str]]:
    catalog = state if isinstance(state, dict) else {}
    profiles = catalog.get("profiles")
    if isinstance(profiles, dict):
        own = profiles.get(profile.strip().lower() or focus_areas.DEFAULT_FOCUS_PROFILE)
        if isinstance(own, dict) and own.get("focuses"):
            catalog = own
    raw_focuses = catalog.get("focuses")
    raw_features = catalog.get("features")
    focuses = (
        {name.casefold() for name in raw_focuses if isinstance(name, str)}
        if isinstance(raw_focuses, list)
        else set()
    )
    features = (
        {
            key.casefold(): value
            for key, value in raw_features.items()
            if isinstance(key, str) and isinstance(value, str)
        }
        if isinstance(raw_features, dict)
        else {}
    )
    return focuses, features


def build_profile_health(
    profiles: list[dict],
    focus_state: dict | None,
    routes: set[str],
    parameter_keys: set[str] | None,
) -> dict:
    """Validate profile references; ``None`` means a catalog was unavailable."""
    canonical_features = {feature.casefold() for feature in CANONICAL_FEATURES}
    results: list[dict] = []

    for profile in profiles:
        if not isinstance(profile, dict) or not isinstance(profile.get("name"), str):
            continue

        name = profile["name"]
        focuses, focus_features = _focus_catalog(focus_state, name)
        warnings: list[dict] = []
        seen: set[tuple[str, str, str]] = set()

        for field in ("in_scope", "out_of_scope"):
            entries = profile.get(field)
            if not isinstance(entries, list):
                continue
            for raw in entries:
                if not isinstance(raw, str):
                    continue
                reference = _reference(raw)
                if reference is None:
                    continue
                prefix, target = reference

                if prefix == _FOCUS:
                    if focus_state is None:
                        continue
                    kind = "orphaned_focus_area"
                    focus = target.casefold()
                    if focus not in focuses:
                        reason = f"focus area {target!r} no longer exists"
                    else:
                        mapped = focus_features.get(focus)
                        if not mapped or mapped.casefold() in canonical_features:
                            continue
                        reason = (
                            f"focus area {target!r} maps to retired feature {mapped!r}"
                        )
                elif prefix == _ROUTE:
                    if target in routes:
                        continue
                    kind = "retired_route"
                    reason = f"route {target!r} is retired or unreachable"
                elif prefix == _PARAM:
                    if parameter_keys is None or target in parameter_keys:
                        continue
                    kind = "inactive_parameter"
                    reason = f"parameter {target!r} is inactive"
                else:
                    continue

                dedupe_key = (kind, field, raw)
                if dedupe_key in seen:
                    continue
                seen.add(dedupe_key)
                warnings.append(
                    {
                        "kind": kind,
                        "reference": raw,
                        "field": field,
                        "message": f"Profile {name!r}: {reason}.",
                    }
                )

        results.append(
            {
                "name": name,
                "label": profile.get("label") or name,
                "healthy": not warnings,
                "warnings": warnings,
            }
        )

    return {
        "profiles": results,
        "total_warnings": sum(len(profile["warnings"]) for profile in results),
    }


async def run_profile_health_check() -> dict:
    """Run the scope profile health check, skipping unavailable catalogs."""
    checked_at = _now()
    try:
        profiles = await scope_profiles.list_profiles(strict=True)
    except Exception as exc:
        logger.error("scope profile health check could not load profiles: %s", exc)
        return {
            "profiles": [],
            "total_warnings": 0,
            "checked_at": checked_at,
            "error": str(exc),
        }

    try:
        focus_state = await focus_areas.list_all_focus_states(strict=True)
    except Exception as exc:
        logger.error("scope profile health check skipping focus catalog: %s", exc)
        focus_state = None

    try:
        parameters = await oracle_parameters.get_parameters(strict=True)
        parameter_keys = {
            item["key"]
            for item in parameters
            if isinstance(item, dict) and isinstance(item.get("key"), str)
        }
    except Exception as exc:
        logger.error("scope profile health check skipping parameter catalog: %s", exc)
        parameter_keys = None

    return {
        **build_profile_health(profiles, focus_state, _live_routes(), parameter_keys),
        "checked_at": checked_at,
        "error": None,
    }
