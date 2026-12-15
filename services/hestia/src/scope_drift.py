"""Detect drift between declared Oracle scope and classified stories."""

import logging

from feature_classifier import list_story_features, match_feature
from linear_client import get_backlog
from oracle_scope import get_scope
from scope_profiles import list_profiles
from story_states import ACTIVE_STATES

logger = logging.getLogger(__name__)


def _declared_features(entries: list | None) -> list[str]:
    features = []
    for entry in entries or []:
        if not isinstance(entry, str):
            continue
        feature = match_feature(entry)
        if feature and feature not in features:
            features.append(feature)
    return features


def detect_scope_drift(scope, story_features) -> dict:
    """Return read-only findings for declared scope versus classified stories."""
    if not isinstance(scope, dict) or not isinstance(story_features, dict):
        return {"dormant_features": [], "out_of_scope_stories": []}

    in_scope = scope.get("in_scope") if isinstance(scope.get("in_scope"), list) else []
    out_scope = (
        scope.get("out_of_scope") if isinstance(scope.get("out_of_scope"), list) else []
    )
    declared_in = _declared_features(in_scope)
    declared_out = _declared_features(out_scope)
    classified_features = {
        feature
        for feature in story_features.values()
        if isinstance(feature, str) and feature
    }

    return {
        "dormant_features": [
            {"feature": feature}
            for feature in declared_in
            if feature not in classified_features
        ],
        "out_of_scope_stories": [
            {"identifier": identifier, "feature": feature}
            for identifier, feature in story_features.items()
            if isinstance(feature, str) and feature in declared_out
        ],
    }


async def run_scope_drift_check() -> dict:
    """Load current scope and classifications, returning fail-soft findings."""
    try:
        scope = await get_scope()
        story_features = await list_story_features()
        findings = detect_scope_drift(scope, story_features)
        return {
            "scope_version": scope.get("version"),
            "total_classified_stories": len(story_features),
            "dormant_features": findings["dormant_features"],
            "out_of_scope_stories": findings["out_of_scope_stories"],
            "error": None,
        }
    except Exception as exc:
        logger.error("scope drift check failed", exc_info=True)
        return {
            "scope_version": None,
            "total_classified_stories": 0,
            "dormant_features": [],
            "out_of_scope_stories": [],
            "error": str(exc),
        }


async def run_profile_drift_check() -> dict:
    """Load per-profile drift findings against the active backlog."""
    try:
        backlog = await get_backlog()
        active_ids = {
            story.get("identifier")
            for story in backlog
            if story.get("identifier") and story.get("state") in ACTIVE_STATES
        }
        story_features = await list_story_features()
        active_features = {
            identifier: feature
            for identifier, feature in story_features.items()
            if identifier in active_ids
        }
        profiles = await list_profiles()
        results = []
        for profile in profiles:
            finding = detect_scope_drift(profile, active_features)
            results.append(
                {
                    "name": profile["name"],
                    "label": profile.get("label") or profile["name"],
                    "drifted": bool(
                        finding["dormant_features"]
                        or finding["out_of_scope_stories"]
                    ),
                    "dormant_features": finding["dormant_features"],
                    "out_of_scope_stories": finding["out_of_scope_stories"],
                }
            )
        return {
            "profiles": results,
            "total_classified_stories": len(active_features),
            "error": None,
        }
    except Exception as exc:
        logger.error("scope profile drift check failed", exc_info=True)
        return {
            "profiles": [],
            "total_classified_stories": 0,
            "error": str(exc),
        }
