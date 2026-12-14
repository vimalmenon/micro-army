"""Detect drift between declared Oracle scope and classified stories."""

import logging

from feature_classifier import list_story_features, match_feature
from oracle_scope import get_scope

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
