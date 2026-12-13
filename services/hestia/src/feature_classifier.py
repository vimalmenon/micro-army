"""Story feature classification — assign active stories to canonical feature areas."""

import logging
from datetime import datetime, timezone

from clio_client import get_item, put_item, query_items
from linear_client import get_backlog
from pythia_client import generate_text

logger = logging.getLogger(__name__)

FEATURES_APP = "story-features"

CANONICAL_FEATURES: list[str] = [
    "Product Owner",
    "Oracle",
    "Blog Writer",
    "YouTube Script",
    "Code Analyst",
    "Wiki",
    "Q&A",
    "UX Designer",
    "Marketing",
    "Observability",
]


def match_feature(text: str | None) -> str | None:
    """Return the longest canonical feature name found in text."""
    if not text:
        return None

    lowered = text.casefold()
    matches = [
        feature for feature in CANONICAL_FEATURES if feature.casefold() in lowered
    ]
    return max(matches, key=len) if matches else None


async def classify_story(story: dict) -> str:
    """Classify a story into one canonical feature area."""
    features = "\n".join(f"- {feature}" for feature in CANONICAL_FEATURES)
    prompt = (
        "Classify this Linear story into exactly one of the canonical feature "
        'areas below, or return exactly "unclassified". Do not invent or explain '
        "the answer.\n\n"
        f"Canonical feature areas:\n{features}\n\n"
        f"Identifier: {story.get('identifier', '')}\n"
        f"Title: {story.get('title', '')}\n"
        f"Description: {story.get('description', '')}"
    )
    reply = await generate_text(
        prompt,
        system=(
            "Return only one canonical feature name or the literal " '"unclassified".'
        ),
    )
    normalized = reply.strip().strip("\"'").strip()

    for feature in CANONICAL_FEATURES:
        if normalized.casefold() == feature.casefold():
            return feature
    if normalized.casefold() == "unclassified":
        return "unclassified"

    matched = match_feature(normalized)
    return matched or "unclassified"


async def get_feature_for(story_id: str) -> str | None:
    """Return the persisted feature for a story, if present."""
    item = await get_item(FEATURES_APP, story_id)
    feature = item.get("feature") if item else None
    return feature if isinstance(feature, str) else None


async def list_story_features() -> dict[str, str]:
    """Return all persisted story-to-feature mappings."""
    items = await query_items(FEATURES_APP)
    result: dict[str, str] = {}
    for item in items:
        item_id = item.get("id")
        feature = item.get("feature")
        if (
            isinstance(item_id, str)
            and item_id
            and isinstance(feature, str)
            and feature
        ):
            result[item_id] = feature
    return result


async def classify_backlog(dry_run: bool = False) -> dict:
    """Classify and optionally persist all active Linear stories.

    Idempotent (upsert by story id), fail-soft per story (a classify or persist
    error is logged and skipped so it is retried next run — never marks a story
    ``unclassified`` on a transient upstream failure), and never touches
    Done/Canceled/etc. (filtered out by ``_active_stories``).
    """
    from po import _active_stories  # lazy import to avoid circular import

    backlog = await get_backlog()
    active = _active_stories(backlog)
    classified = 0
    unclassified = 0
    by_feature: dict[str, int] = {}

    for story in active:
        identifier = story.get("identifier")
        if not identifier:
            continue
        try:
            feature = await classify_story(story)
        except Exception:
            logger.exception("failed to classify story %s", identifier)
            continue  # skip on error: retry next run, never persist a guess

        if feature == "unclassified":
            unclassified += 1
        else:
            classified += 1
            by_feature[feature] = by_feature.get(feature, 0) + 1

        if dry_run:
            continue

        try:
            await put_item(
                FEATURES_APP,
                identifier,
                feature=feature,
                title=story.get("title") or "",
                updated_at=datetime.now(timezone.utc).isoformat(),
            )
        except Exception:
            logger.exception("failed to persist feature for story %s", identifier)

    return {
        "classified": classified,
        "unclassified": unclassified,
        "by_feature": by_feature,
        "skipped_done": len(backlog) - len(active),
    }
