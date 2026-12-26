"""QA feature scanner producing structured business-logic documentation (COM-53).

The scan surface adapts to the active/explicit profile scope: it reads the
profile scope definition from the Oracle scope store (``scope:<profile>``),
selects the features/routes/endpoints that belong to that profile, and writes
structured business-logic documentation per feature into Clio KV.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any

import oracle_scope
import pythia_client
import scope_profiles
from clio_client import put_item, query_items
from feature_catalog import (
    FEATURE_API_ENDPOINTS,
    FEATURE_DESCRIPTIONS,
    FEATURE_OWNING_AGENTS,
    FEATURE_ROUTES,
)
from feature_classifier import FEATURE_KEYS
from shared.profiles import STORY_PROFILES, features_for_profile

logger = logging.getLogger(__name__)

QA_FEATURE_DOCS_APP = "qa-feature-docs"
QA_FEATURE_RUNS_APP = "qa-feature-runs"
AGENT_ID = "quality-analyst"
MAX_SCOPE_TEXT = 4000

DOC_FIELDS = (
    "purpose",
    "summary",
    "business_rules",
    "workflow_steps",
    "inputs",
    "outputs",
    "actors",
    "dependencies",
    "states",
    "edge_cases",
    "gaps",
)

SYSTEM_PROMPT = (
    "You are the Complete Automate QA feature scanner. Given one product feature's "
    "metadata (name, description, UI routes, API endpoints, owning agent and profile "
    "scope), produce structured business-logic documentation as STRICT JSON with "
    'exactly these keys: {"purpose": str, "summary": str, "business_rules": [str], '
    '"workflow_steps": [str], "inputs": [str], "outputs": [str], "actors": [str], '
    '"dependencies": [str], "states": [str], "edge_cases": [str], "gaps": [str]}. '
    "Ground every statement in the supplied metadata and profile scope; do not invent "
    "unobserved endpoints. Return only the JSON object, no prose or markdown fences."
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _strip(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _strings(value: object) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    out: list[str] = []
    for item in value:
        text = _strip(item)
        if text and text not in out:
            out.append(text)
    return out


def feature_entries() -> list[dict[str, Any]]:
    """Return all canonical feature metadata entries."""
    entries = []
    for slug, meta in FEATURE_KEYS.items():
        entries.append(
            {
                "key": slug,
                "name": str(meta.get("name") or slug),
                "aliases": _strings(meta.get("aliases")),
                "description": FEATURE_DESCRIPTIONS.get(slug, ""),
                "owning_agent": FEATURE_OWNING_AGENTS.get(slug, ""),
                "routes": list(FEATURE_ROUTES.get(slug, [])),
                "api_endpoints": list(FEATURE_API_ENDPOINTS.get(slug, [])),
            }
        )
    return entries


def _feature_haystack(feature: dict[str, Any]) -> list[str]:
    return [
        feature.get("key", ""),
        feature.get("name", ""),
        *feature.get("aliases", []),
        feature.get("description", ""),
        *feature.get("routes", []),
        *feature.get("api_endpoints", []),
    ]


def _names_feature(entry: str, feature: dict[str, Any]) -> bool:
    wanted = _strip(entry).lower()
    if not wanted:
        return False
    names = {
        _strip(feature.get("key")).lower(),
        _strip(feature.get("name")).lower(),
        *(_strip(alias).lower() for alias in feature.get("aliases", [])),
    }
    names.discard("")
    return wanted in names


def _matches_entry(entry: str, feature: dict[str, Any]) -> bool:
    wanted = _strip(entry).lower()
    if not wanted:
        return False
    if _names_feature(wanted, feature):
        return True
    return any(
        wanted in haystack.lower() or haystack.lower() in wanted
        for haystack in _feature_haystack(feature)
        if haystack
    )


def select_scoped_features(
    profile: str, scope: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    """Select features/routes/endpoints belonging to a profile scope."""
    profile_names = set(features_for_profile(profile))
    all_features = feature_entries()
    base = [f for f in all_features if f["name"] in profile_names]

    scope = scope if isinstance(scope, dict) else {}
    in_entries = _strings(scope.get("in_scope"))
    out_entries = _strings(scope.get("out_of_scope"))

    excluded = {
        f["key"]
        for f in all_features
        if any(_matches_entry(entry, f) for entry in out_entries)
    }
    explicit = [f for f in all_features if any(_names_feature(e, f) for e in in_entries)]

    selected: list[dict[str, Any]] = list(base)
    if in_entries and explicit:
        unmatched = [
            entry
            for entry in in_entries
            if not any(_names_feature(entry, f) for f in all_features)
        ]
        # Narrow to explicitly named features only when the scope lists just
        # feature names (e.g. in_scope: ["SEO"]); broad remit prose keeps the
        # profile's full feature map.
        if not unmatched:
            narrowed = [f for f in base if f in explicit]
            selected = narrowed or explicit
    for feature in explicit:
        if feature not in selected and feature["key"] not in excluded:
            selected.append(feature)

    selected = [f for f in selected if f["key"] not in excluded]
    order = {slug: index for index, slug in enumerate(FEATURE_KEYS)}
    selected.sort(key=lambda f: order.get(f["key"], 999))
    return selected


async def load_profile_scope(profile: str) -> dict[str, Any]:
    """Read the profile scope definition (``scope:<profile>``) fail-soft."""
    try:
        scope = await oracle_scope.get_scope(profile)
        scope = dict(scope) if isinstance(scope, dict) else {}
        scope["source"] = "oracle_scope"
    except Exception as exc:  # noqa: BLE001 — fall back to seeded scope defaults
        logger.warning("could not load scope for %s: %s", profile, exc)
        scope = dict(oracle_scope.PROFILE_SCOPE_DEFAULTS.get(profile, {}))
        scope["source"] = "defaults"
    scope["profile"] = profile
    scope["in_scope"] = _strings(scope.get("in_scope"))
    scope["out_of_scope"] = _strings(scope.get("out_of_scope"))
    scope["scope_text"] = _strip(scope.get("scope_text"))[:MAX_SCOPE_TEXT]
    return scope


def _fallback_business_logic(
    feature: dict[str, Any], profile: str, error: str = ""
) -> dict[str, Any]:
    name = feature["name"]
    agent = feature.get("owning_agent") or "platform"
    routes = feature.get("routes") or []
    endpoints = feature.get("api_endpoints") or []
    description = feature.get("description") or f"{name} feature"
    rules = [f"Owned by {agent}: {description}"] if description else []
    workflow = [f"Entry point: {route}" for route in routes] + [
        f"API call: {endpoint}" for endpoint in endpoints
    ]
    gaps = [
        "Business logic inferred from feature catalog metadata; review runtime behavior."
    ]
    if error:
        gaps.append(f"Structured LLM documentation unavailable: {error}")
    return {
        "purpose": description,
        "summary": f"{name} for the {profile} profile with {len(routes)} route(s) and {len(endpoints)} API endpoint(s).",
        "business_rules": rules,
        "workflow_steps": workflow,
        "inputs": [f"Requests to {endpoint}" for endpoint in endpoints] or ["User request"],
        "outputs": [f"Responses from {route}" for route in routes] or ["Feature response"],
        "actors": ["admin console user" if profile == "admin" else "site visitor", agent],
        "dependencies": ["hestia", "clio"],
        "states": ["live"],
        "edge_cases": ["Upstream service unavailable — degraded fail-soft response"],
        "gaps": gaps,
    }


def _parse_business_logic(raw: str) -> dict[str, Any]:
    text = _strip(raw)
    if text.startswith("```"):
        text = text[3:]
        if text.lower().startswith("json"):
            text = text[4:]
        if text.endswith("```"):
            text = text[:-3]
        text = text.strip()
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("Expected a JSON object")
    parsed: dict[str, Any] = {}
    for field in DOC_FIELDS:
        value = data.get(field)
        if field in ("purpose", "summary"):
            parsed[field] = _strip(value)
        else:
            parsed[field] = _strings(value)
    if not parsed.get("purpose"):
        raise ValueError("Missing purpose")
    return parsed


async def analyze_feature(
    feature: dict[str, Any], profile: str, scope: dict[str, Any]
) -> dict[str, Any]:
    """Produce structured business-logic documentation for one feature."""
    scope_summary = {
        "profile": profile,
        "scope_text": scope.get("scope_text", ""),
        "in_scope": scope.get("in_scope", []),
        "out_of_scope": scope.get("out_of_scope", []),
        "source": scope.get("source", ""),
    }
    prompt = (
        f"Profile: {profile}\n"
        f"Profile scope: {json.dumps(scope_summary)}\n"
        "Feature metadata:\n"
        f"{json.dumps(feature, indent=2)[:6000]}\n\n"
        "Return the requested strict JSON business-logic documentation."
    )
    degraded = False
    error = ""
    source = "pythia"
    try:
        raw = await pythia_client.generate_text(prompt, system=SYSTEM_PROMPT)
        business_logic = _parse_business_logic(raw)
    except Exception as exc:  # noqa: BLE001 — fall back to deterministic docs
        logger.warning(
            "qa feature scanner LLM documentation failed for %s/%s: %s",
            profile,
            feature.get("key"),
            exc,
        )
        degraded = True
        error = str(exc)
        source = "fallback"
        business_logic = _fallback_business_logic(feature, profile, error)

    doc = {
        "profile": profile,
        "feature_key": feature["key"],
        "feature": feature["name"],
        "name": feature["name"],
        "description": feature.get("description", ""),
        "owning_agent": feature.get("owning_agent", ""),
        "routes": list(feature.get("routes", [])),
        "api_endpoints": list(feature.get("api_endpoints", [])),
        "status": "live",
        "scope_profile": profile,
        "scope": scope_summary,
        "business_logic": business_logic,
        "documentation": business_logic,
        "documentation_source": source,
        "degraded": degraded,
        "generated_at": _now(),
    }
    doc.update(business_logic)
    if error:
        doc["error"] = error
    return doc


async def _store_doc(doc: dict[str, Any], errors: list[str]) -> None:
    key = f"{doc['profile']}:{doc['feature_key']}"
    try:
        await put_item(QA_FEATURE_DOCS_APP, key, **doc)
    except Exception as exc:  # noqa: BLE001 — scan still returns docs
        logger.warning("could not store QA feature doc %s: %s", key, exc)
        errors.append(f"could not store {doc['feature_key']}")


def _normalize_profile(profile: str) -> str:
    name = _strip(profile).lower()
    if name not in STORY_PROFILES:
        raise ValueError(
            f"unknown profile '{profile}' (allowed: {', '.join(STORY_PROFILES)})"
        )
    return name


async def analyze_qa_features(
    profile: str | None = None, *, feature: str | None = None
) -> dict[str, Any]:
    """Run the QA feature scanner for one profile scope and store docs."""
    if profile is None:
        profile = await scope_profiles.get_active_story_profile()
    profile = _normalize_profile(profile)
    scope = await load_profile_scope(profile)
    features = select_scoped_features(profile, scope)
    if feature:
        wanted = _strip(feature).lower()
        features = [
            f
            for f in features
            if wanted
            in {
                f["key"].lower(),
                f["name"].lower(),
                *(a.lower() for a in f.get("aliases", [])),
            }
        ]
        if not features:
            raise ValueError(
                f"feature '{feature}' is not in the {profile} profile scope"
            )

    errors: list[str] = []
    docs = []
    for entry in features:
        doc = await analyze_feature(entry, profile, scope)
        await _store_doc(doc, errors)
        docs.append(doc)

    result = {
        "generated_at": _now(),
        "profile": profile,
        "scope": {
            "profile": profile,
            "source": scope.get("source", ""),
            "scope_text": scope.get("scope_text", ""),
            "in_scope": scope.get("in_scope", []),
            "out_of_scope": scope.get("out_of_scope", []),
        },
        "feature_count": len(docs),
        "features": docs,
        "items": docs,
        "errors": errors,
        "degraded": bool(errors) or any(doc.get("degraded") for doc in docs),
    }
    return result


async def run_qa_feature_scan(profile: str | None = None) -> dict[str, Any]:
    """Scheduled scan entry point: one profile, or every story profile."""
    profiles = [profile] if profile else list(STORY_PROFILES)
    start = _now()
    results = []
    errors: list[str] = []
    for name in profiles:
        try:
            results.append(await analyze_qa_features(name))
        except Exception as exc:  # noqa: BLE001 — one profile failure doesn't stop others
            logger.warning("QA feature scan failed for %s: %s", name, exc)
            errors.append(f"{name}: {exc}")
    total_features = sum(item.get("feature_count", 0) for item in results)
    summary = {
        "generated_at": start,
        "profiles": results,
        "profile_count": len(results),
        "total_features": total_features,
        "errors": errors,
        "degraded": bool(errors) or any(item.get("degraded") for item in results),
    }
    try:
        await put_item(
            QA_FEATURE_RUNS_APP,
            f"run:{start}",
            **summary,
        )
    except Exception as exc:  # noqa: BLE001 — run history is best effort
        logger.warning("could not store QA feature scan run: %s", exc)
    return summary


async def list_feature_docs(profile: str | None = None) -> list[dict[str, Any]]:
    """List stored QA feature documentation, optionally filtered by profile."""
    try:
        items = await query_items(QA_FEATURE_DOCS_APP)
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not query QA feature docs: %s", exc)
        return []
    docs = [item for item in items or [] if isinstance(item, dict)]
    if profile:
        name = _normalize_profile(profile)
        docs = [doc for doc in docs if doc.get("profile") == name]
    docs.sort(key=lambda d: (str(d.get("profile") or ""), str(d.get("feature_key") or "")))
    return docs


# Backwards-friendly alias used by routes/tests.
get_feature_docs = list_feature_docs
