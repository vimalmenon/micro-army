"""Story feature classification for canonical feature areas and progress rollups."""

import asyncio
import logging
import re
import time
from datetime import datetime, timezone

from agent_lessons import inject_lessons
from clio_client import get_item, put_item, query_items
from config import settings
from issue_client import get_backlog
from pythia_client import generate_text
from shared.profiles import (
    STORY_PROFILES,
    ProfileFeatureMapError,
    ProfileLabelError,
    feature_profile,
    profile_for_feature,
    validate_profile_features,
    validate_profile_if_present,
)

logger = logging.getLogger(__name__)

FEATURES_APP = "story-features"
CLASSIFIER_AGENT_ID = "feature-classifier"
TERMINAL_STATES = {"Done", "Canceled", "Duplicate"}

FEATURE_ALIASES: dict[str, str] = {
    "po": "Product Owner",
    "ux": "UX Designer",
    "content strategist": "Content Strategy",
}

FEATURE_KEYS: dict[str, dict[str, object]] = {
    "product-owner": {"name": "Product Owner", "aliases": ["po"]},
    "oracle": {"name": "Oracle", "aliases": []},
    "blog-writer": {"name": "Blog Writer", "aliases": []},
    "youtube-script": {"name": "YouTube Script", "aliases": []},
    "code-analyst": {"name": "Code Analyst", "aliases": []},
    "wiki": {"name": "Wiki", "aliases": []},
    "qa": {"name": "Q&A", "aliases": []},
    "ux-designer": {"name": "UX Designer", "aliases": ["ux"]},
    "marketing": {"name": "Marketing", "aliases": []},
    "observability": {"name": "Observability", "aliases": []},
    "seo": {"name": "SEO", "aliases": []},
    "content-strategy": {"name": "Content Strategy", "aliases": ["content strategist"]},
    "governance": {"name": "Governance", "aliases": ["compliance", "policy"]},
    "security": {"name": "Security", "aliases": ["audit"]},
}

SLUG_BY_FEATURE: dict[str, str] = {
    str(entry["name"]): slug for slug, entry in FEATURE_KEYS.items()
}

CANONICAL_FEATURES: list[str] = [str(entry["name"]) for entry in FEATURE_KEYS.values()]

# Fail at import time if the profile map drifts from the canonical feature list.
validate_profile_features(CANONICAL_FEATURES)

_ON_CREATE_CLASSIFY_TIMEOUT = 15.0

# Feature catalog store that holds manually-added (self-improving) categories.
FEATURE_CATALOG_APP = "feature-catalog"

_dynamic_feature_cache: tuple[float, list[str]] | None = None
_DYNAMIC_FEATURE_TTL_SECONDS = 300.0


async def _load_dynamic_features() -> list[str]:
    """Return feature names added through the self-improving PO API.

    Reads the feature-catalog store for manually-added entries whose canonical
    feature key is not already in the hardcoded list, and returns their names so
    ``classify_story`` can recognise them. Cached briefly to avoid a Clio read
    per classification.
    """
    global _dynamic_feature_cache
    now = time.monotonic()
    if _dynamic_feature_cache is not None and now < _dynamic_feature_cache[0]:
        return _dynamic_feature_cache[1]
    try:
        items = await query_items(FEATURE_CATALOG_APP)
        known = {feature.casefold() for feature in CANONICAL_FEATURES}
        names: list[str] = []
        for item in items:
            name = item.get("canonical_feature_key") or item.get("name")
            if isinstance(name, str) and name and name.casefold() not in known:
                names.append(name)
        _dynamic_feature_cache = (now + _DYNAMIC_FEATURE_TTL_SECONDS, names)
        return names
    except Exception:
        logger.warning("failed to load dynamic features", exc_info=True)
        return (_dynamic_feature_cache[1] if _dynamic_feature_cache else [])


def match_feature(text: str | None) -> str | None:
    """Return the longest canonical feature name found in text."""
    if not text:
        return None

    lowered = text.casefold()
    matches = [
        feature for feature in CANONICAL_FEATURES if feature.casefold() in lowered
    ]
    if matches:
        return max(matches, key=len)

    for alias, feature in FEATURE_ALIASES.items():
        if re.search(rf"\b{re.escape(alias)}\b", lowered):
            return feature

    logger.info("focus text %r did not map to a canonical feature", text)
    return None


def profile_suggestion(story: dict, feature: str | None = None) -> dict:
    """Suggest a story profile from the feature map, honouring explicit labels.

    An explicit ``profile:<name>`` label (or [profile] title tag) always wins.
    Otherwise the story's feature (supplied or matched from title+description)
    is looked up in shared.profiles.PROFILE_FEATURES. Unmapped features yield
    no suggestion.
    """
    labels = story.get("labels") if isinstance(story, dict) else None
    title = str((story or {}).get("title") or "")
    explicit = None
    try:
        explicit = validate_profile_if_present(labels)
    except ProfileLabelError:
        explicit = None
    if explicit is None:
        normalized_title = title.lstrip()
        for profile_name in STORY_PROFILES:
            prefix = f"[{profile_name}]"
            if normalized_title == prefix or normalized_title.startswith(f"{prefix} "):
                explicit = profile_name
                break
    resolved_feature = feature or match_feature(
        f"{title}\n{(story or {}).get('description') or ''}"
    )
    if resolved_feature not in CANONICAL_FEATURES:
        resolved_feature = None
    mapped = feature_profile(resolved_feature) if resolved_feature else None
    profile = explicit or mapped
    return {
        "profile": profile,
        "explicit": explicit is not None,
        "suggested_profile": None if explicit is not None else mapped,
        "source": "label" if explicit is not None else ("feature" if mapped else None),
        "feature": resolved_feature,
    }


def suggested_profile_for_story(story: dict, feature: str | None = None) -> str | None:
    """Return the explicit or feature-suggested profile for a story."""
    return profile_suggestion(story, feature)["profile"]

suggest_profile_for_story = suggested_profile_for_story
profile_for_story = suggested_profile_for_story


async def classify_story(story: dict) -> str:
    """Classify a story into one canonical feature area."""
    dynamic = await _load_dynamic_features()
    features = "\n".join(
        f"- {feature}" for feature in [*CANONICAL_FEATURES, *dynamic]
    )
    prompt = (
        "Classify this Linear story into exactly one of the canonical feature "
        'areas below, or return exactly "unclassified". Do not invent or explain '
        "the answer.\n\n"
        f"Canonical feature areas:\n{features}\n\n"
        f"Identifier: {story.get('identifier', '')}\n"
        f"Title: {story.get('title', '')}\n"
        f"Description: {story.get('description', '')}"
    )
    system = await inject_lessons(
        CLASSIFIER_AGENT_ID,
        'Return only one canonical feature name or the literal "unclassified".',
    )
    reply = await generate_text(prompt, system=system)
    normalized = reply.strip().strip("\"'").strip()

    for feature in [*CANONICAL_FEATURES, *dynamic]:
        if normalized.casefold() == feature.casefold():
            return feature
    if normalized.casefold() == "unclassified":
        return "unclassified"

    matched = match_feature(normalized)
    return matched or "unclassified"


async def classify_story_on_create(
    identifier: str, title: str, description: str = "", labels: list[str] | None = None
) -> str | None:
    """Classify a newly-created story synchronously and persist its feature (fail-soft, bounded).

    Deterministic substring/alias match first (no LLM); fall back to the LLM
    classify_story bounded by a timeout. Persists to the FEATURES_APP store when a
    canonical feature resolves. Never raises; returns the persisted feature or None.
    """
    try:
        text = f"{title}\n{description}"
        feature = match_feature(text)
        if not feature:
            feature = await asyncio.wait_for(
                classify_story(
                    {
                        "identifier": identifier,
                        "title": title,
                        "description": description,
                    }
                ),
                timeout=_ON_CREATE_CLASSIFY_TIMEOUT,
            )
        known = set(CANONICAL_FEATURES) | set(await _load_dynamic_features())
        if feature in known:
            suggestion = profile_suggestion(
                {"title": title, "description": description, "labels": labels or []},
                feature,
            )
            await put_item(
                FEATURES_APP,
                identifier,
                feature=feature,
                title=title,
                suggested_profile=suggestion["profile"] or "",
                profile_source=suggestion["source"] or "",
                updated_at=datetime.now(timezone.utc).isoformat(),
            )
            return feature
    except Exception:
        logger.warning(
            "failed to classify story %s on create", identifier, exc_info=True
        )
    return None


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


async def classify_backlog(dry_run: bool = False, batch: int | None = None) -> dict:
    """Classify bounded, unmapped Linear story leaves, including terminal stories.

    Idempotent (skips already-persisted stories), fail-soft per story (a
    classify or persist error is logged and skipped so it is retried next run —
    never marks a story ``unclassified`` on a transient upstream failure), and
    bounded by ``CLASSIFY_BATCH`` so a run only does a fixed number of LLM
    classifications. Active stories sort before terminal (Done/Canceled/
    Duplicate) stories so the relevant set is classified first; Archived stories
    and epics are excluded.
    """
    backlog = await get_backlog()
    mapping = await list_story_features()
    parent_ids = {story.get("parent") for story in backlog if story.get("parent")}
    leaves = [
        story
        for story in backlog
        if story.get("identifier") not in parent_ids
        and (story.get("state") or "") != "Archived"
    ]
    unmapped = [story for story in leaves if story.get("identifier") not in mapping]
    unmapped.sort(key=lambda story: (story.get("state") or "") in TERMINAL_STATES)
    limit = batch if batch is not None else settings.classify_batch
    selected = unmapped[:limit]
    classified = 0
    unclassified = 0
    by_feature: dict[str, int] = {}
    profile_suggestions: dict[str, str] = {}

    for story in selected:
        identifier = story.get("identifier")
        if not identifier:
            continue
        try:
            feature = await classify_story(story)
        except Exception:
            logger.exception("failed to classify story %s", identifier)
            continue

        if feature == "unclassified":
            unclassified += 1
        else:
            classified += 1
            by_feature[feature] = by_feature.get(feature, 0) + 1
            suggestion = profile_suggestion(story, feature)
            if suggestion["suggested_profile"]:
                profile_suggestions[identifier] = suggestion["suggested_profile"]

        if dry_run:
            continue

        try:
            suggestion = profile_suggestion(story, feature)
            await put_item(
                FEATURES_APP,
                identifier,
                feature=feature,
                title=story.get("title") or "",
                suggested_profile=suggestion["profile"] or "",
                profile_source=suggestion["source"] or "",
                updated_at=datetime.now(timezone.utc).isoformat(),
            )
        except Exception:
            logger.exception("failed to persist feature for story %s", identifier)

    return {
        "classified": classified,
        "unclassified": unclassified,
        "by_feature": by_feature,
        "skipped_mapped": len(leaves) - len(unmapped),
        "batch_full": len(unmapped) > limit,
        "profile_suggestions": profile_suggestions,
    }


async def rollup_story_features() -> dict:
    """Return deterministic done/total progress from persisted story features."""
    backlog, mapping = await asyncio.gather(get_backlog(), list_story_features())
    done_states = {"Done", "Canceled", "Duplicate"}
    leaves = [
        story
        for story in backlog
        if story.get("parent") and (story.get("state") or "") != "Archived"
    ]
    features: dict[str, dict[str, int]] = {
        feature: {"done": 0, "total": 0} for feature in CANONICAL_FEATURES
    }
    unclassified = {"done": 0, "total": 0}
    done_stories = 0

    for story in leaves:
        identifier = story.get("identifier")
        feature = mapping.get(identifier) if identifier else None
        is_done = story.get("state") in done_states
        bucket = features[feature] if feature in features else unclassified
        bucket["total"] += 1
        if is_done:
            bucket["done"] += 1
            done_stories += 1

    return {
        "features": [
            {
                "feature": feature,
                "done": features[feature]["done"],
                "total": features[feature]["total"],
            }
            for feature in CANONICAL_FEATURES
        ],
        "unclassified": {
            "feature": "unclassified",
            "done": unclassified["done"],
            "total": unclassified["total"],
        },
        "total_stories": len(leaves),
        "done_stories": done_stories,
        "classified": len(mapping),
        "unclassified_count": unclassified["total"],
        "computed_at": datetime.now(timezone.utc).isoformat(),
        "stale_after_minutes": settings.rollup_stale_after_minutes,
    }


async def feature_stories(feature: str) -> list[dict]:
    """Return the leaf stories contributing to a feature rollup.

    Mirrors ``rollup_story_features`` leaf/bucket semantics exactly so that
    ``len(feature_stories(f)) == rollup total for f`` and the done count matches
    (the auditability invariant the drill-down UI relies on).
    """
    if feature not in CANONICAL_FEATURES and feature != "unclassified":
        return []

    backlog, mapping = await asyncio.gather(get_backlog(), list_story_features())
    leaves = [
        story
        for story in backlog
        if story.get("parent") and (story.get("state") or "") != "Archived"
    ]

    def belongs(story: dict) -> bool:
        identifier = story.get("identifier")
        mapped_feature = mapping.get(identifier) if identifier else None
        if feature == "unclassified":
            return mapped_feature is None or mapped_feature not in CANONICAL_FEATURES
        return mapped_feature == feature

    stories = [
        {
            "identifier": story.get("identifier") or "",
            "title": story.get("title") or "",
            "state": story.get("state") or "",
            "parent": story.get("parent"),
        }
        for story in leaves
        if belongs(story)
    ]
    return sorted(stories, key=lambda story: (story["state"], story["identifier"]))
