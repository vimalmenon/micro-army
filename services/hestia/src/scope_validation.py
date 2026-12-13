"""Validation ruleset for Oracle scope changes (COM-864).

Runs before a scope mutation is applied and detects transitions that would
orphan in-flight work or remove a feature that still has stories attached.
"""

import logging
import re

from linear_client import get_backlog

logger = logging.getLogger(__name__)

IN_FLIGHT_STATES = {"In Progress", "Todo"}
ARCHIVED_STATES = {"Done", "Canceled", "Archived"}
_STOPWORDS = {
    "the",
    "a",
    "an",
    "and",
    "or",
    "of",
    "for",
    "to",
    "with",
    "in",
    "on",
    "at",
    "by",
}


class ScopeConflictError(Exception):
    def __init__(self, conflicts: list[dict], message: str | None = None):
        self.conflicts = conflicts
        self.message = (
            "scope change conflicts with in-flight stories"
            if message is None
            else message
        )
        super().__init__(self.message)


def compute_removed_features(
    current_in: list[str], proposed_in: list[str], proposed_out: list[str]
) -> list[str]:
    """Return the features removed from scope by the proposed change.

    A feature is removed when it is currently in scope but absent from the
    proposed in-scope list — whether dropped entirely or moved to out-of-scope.
    Features added to ``proposed_out`` that were never in scope are NOT removals.
    """
    return [feature for feature in current_in if feature not in proposed_in]


def _feature_keywords(feature: str) -> list[str]:
    tokens = re.findall(r"[a-z0-9]+", feature.lower())
    return [token for token in tokens if token not in _STOPWORDS and len(token) >= 3]


def _story_matches_feature(story: dict, feature: str) -> bool:
    keywords = _feature_keywords(feature)
    if not keywords:
        return False

    haystack = (
        f"{story.get('title') or ''} {' '.join(story.get('labels') or [])}".lower()
    )
    return any(keyword in haystack for keyword in keywords)


def build_scope_conflicts(
    current_in: list[str],
    proposed_in: list[str],
    proposed_out: list[str],
    backlog: list[dict],
) -> dict:
    conflicts = []
    warnings = []
    archived_story_ids = []

    for feature in compute_removed_features(current_in, proposed_in, proposed_out):
        in_flight = [
            story
            for story in backlog
            if story.get("state") in IN_FLIGHT_STATES
            and _story_matches_feature(story, feature)
        ]
        archived = [
            story
            for story in backlog
            if story.get("state") in ARCHIVED_STATES
            and _story_matches_feature(story, feature)
        ]

        if in_flight:
            ids = [
                story.get("identifier")
                for story in in_flight
                if story.get("identifier") is not None
            ]
            conflicts.append(
                {
                    "feature": feature,
                    "conflicting_story_ids": ids,
                    "message": (
                        f"Cannot remove feature '{feature}': "
                        f"{len(ids)} in-flight stories depend on it"
                    ),
                }
            )
        elif archived:
            ids = [
                story.get("identifier")
                for story in archived
                if story.get("identifier") is not None
            ]
            archived_story_ids.extend(ids)
            warnings.append(
                {
                    "feature": feature,
                    "archived_story_ids": ids,
                    "message": f"Removed feature '{feature}' has {len(ids)} archived stories",
                }
            )

    return {
        "conflicts": conflicts,
        "warnings": warnings,
        "archived_story_ids": archived_story_ids,
    }


async def validate_scope_change(
    current_in: list[str], proposed_in: list[str], proposed_out: list[str]
) -> dict:
    removed = compute_removed_features(current_in, proposed_in, proposed_out)
    if not removed:
        return {"conflicts": [], "warnings": [], "archived_story_ids": []}

    try:
        backlog = await get_backlog()
    except Exception as exc:
        logger.error("scope validation could not read the Linear backlog: %s", exc)
        raise ScopeConflictError(
            [],
            message="could not verify scope change: Linear backlog lookup failed",
        ) from exc

    result = build_scope_conflicts(current_in, proposed_in, proposed_out, backlog)
    if result["conflicts"]:
        raise ScopeConflictError(
            result["conflicts"],
            message="scope change would orphan in-flight stories",
        )

    return result
