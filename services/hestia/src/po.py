"""AI Product Owner — suggestion orchestration (S2.1 + S2.2).

Suggests the next story to pick up and proposes improvements, by feeding the
Linear backlog (and wiki) to the LLM. Propose-only — nothing is auto-created.
"""

import asyncio
import json
import logging
import math
import random
import re
import uuid
from datetime import date, datetime, timedelta, timezone

import httpx
import mnemosyne_client
import post_ship_verification
import profile_guardrails
import scope_profiles
import story_templates
from agent_lessons import inject_active_lessons, inject_lessons
from athena_client import UpstreamError, get_article, search_articles
from clio_client import (
    ClioConflictError,
    get_item,
    get_item_strict,
    put_item,
    put_wiki_article,
    query_items,
    update_item_fields,
)
from code_analysis import analysis_for_story, analysis_line, review_story
from config import settings
from delivery_outcomes import capture_qa_outcome
from duplicate_detector import find_similar_titles
from feature_classifier import (
    classify_story_on_create,
    list_story_features,
    match_feature,
    profile_suggestion,
)
from focus_areas import (
    get_active_focus_area,
    get_active_focus_feature,
    set_active_focus_area,
)
from issue_client import (
    create_issue,
    delete_issue,
    find_user_by_email,
)
from issue_client import get_backlog as _store_get_backlog
from issue_client import (
    get_issue,
    list_issues,
    record_qa_review,
    update_assignee,
    update_issue,
    update_priority,
    update_state,
)
from oracle import list_proposals, oracle_focus
from pythia_client import generate_text
from readiness import epic_qa_checklist, readiness_checklist, story_acceptance_criteria
from scope_allocation import select_creation_profile
from scope_profiles import (
    DEFAULT_ALLOCATIONS,
    get_allocations,
    record_active_profile_usage,
    record_profile_usage,
)
from story_attribution import profile_from_labels
from story_states import (
    ACTIVE_STATES,
    ARCHIVED_STATE,
    BACKLOG_STATE,
    BLOCKED_STATE,
    CANCELED_STATE,
    DONE_STATE,
    IN_PROGRESS_STATE,
    IN_REVIEW_STATE,
    READY_STATE,
    TERMINAL_STATES,
    TODO_STATE,
    normalize_state,
)
from story_structure import (
    StoryStructure,
    has_real_acceptance_criteria,
    is_placeholder_acceptance_criteria,
    structure_children,
    validate_story_structure,
)

from shared.profiles import DEFAULT_STORY_PROFILE, STORY_PROFILES, profile_label
from shared.qa_evidence import is_http_url

logger = logging.getLogger(__name__)

LEAD_STAGE_APP = "CA#Lead"
PO_AGENT_ID = "product-owner"

# States that mean a story is no longer actionable.
_DONE_STATES = set(TERMINAL_STATES)
_UNPICKABLE_STATES = _DONE_STATES | {BLOCKED_STATE}

# Coding pickup (finisher step 2 via suggest_next) may only surface stories
# explicitly promoted to Ready. Todo/Backlog/Pending/Grooming are never
# pickable for coding; an In Progress story is resumed by finisher step 1,
# not re-picked here. The gate lives in the coding-pickup path (suggest_next),
# NOT in _active_stories, because _active_stories also backs the proposal/focus/
# drift functions that need the full non-terminal backlog.
CODING_PICKUP_STATES: frozenset[str] = frozenset({READY_STATE})
ANALYSIS_TOP_N = 5
_analysis_refresh_calls = 0


async def _generate_text_with_lessons(prompt: str) -> str:
    system = await inject_active_lessons(PO_AGENT_ID)
    return (
        await generate_text(prompt, system=system)
        if system
        else await generate_text(prompt)
    )


def reset_analysis_call_count() -> None:
    """Reset the per-refresh analysis_for_story call counter."""
    global _analysis_refresh_calls
    _analysis_refresh_calls = 0


def get_analysis_call_count() -> int:
    """Return analysis_for_story invocations in the current refresh."""
    return _analysis_refresh_calls


# Shared contract: _ACTIVE_STATES mirrors the non-terminal STORY_STATE values in
# vimalmenon/web apps/admin/src/lib/po.ts (STORY_STATE / StoryState). Keep both
# sides in sync when adding or renaming a story state.
# Non-terminal workflow states a story can be transitioned between via the UI.
_ACTIVE_STATES = set(ACTIVE_STATES)

REVIEW_STATE = IN_REVIEW_STATE
QA_AGENT = "quality-analyst"
QA_VERDICTS = {"pass", "fail"}

# The story-structure rule every PO story-generation prompt must state.
_STORY_STRUCTURE_RULE = (
    "Story structure rule: every story must be a main story or a sub-story "
    "linked to a parent (never a standalone story with neither). A main story "
    "must include acceptance criteria. Follow the lifecycle "
    "Ready -> In Progress -> In Review -> Done; In Review is the QA sign-off "
    "gate before a story may be marked Done."
)

# The Product Owner works at story level only. Code-level decisions (which files
# change, the implementation approach, effort/risk sizing, code review) belong to
# the Code Analyst (Apollo) — the PO must not re-decide them.
_PO_SCOPE_RULE = (
    "Scope rule: you decide story-level things only — scope, acceptance criteria, "
    "priority, sequencing and dependencies. You do NOT make code-level decisions: "
    "which files to touch, the implementation approach, effort/risk sizing and code "
    "review are the Code Analyst's (Apollo's) call — use its analysis as an input, "
    "never re-decide it."
)


class NotReadyError(UpstreamError):
    """Raised when a story does not meet its Definition of Ready."""


_QA_REVIEW_FIELDS = [
    "qa_verdict",
    "qa_findings",
    "qa_evidence",
    "qa_reviewed_at",
    "qa_reviewer",
]
_review_locks: dict[str, asyncio.Lock] = {}


def _get_review_lock(identifier: str) -> asyncio.Lock:
    if identifier not in _review_locks:
        _review_locks[identifier] = asyncio.Lock()
    return _review_locks[identifier]


_NEUTRAL_BUCKET_WEIGHT = 10


def _normalize_allocations(allocations: dict | None) -> dict:
    """Return valid allocations or the default allocation map."""
    try:
        if not isinstance(allocations, dict) or set(allocations) != set(
            DEFAULT_ALLOCATIONS
        ):
            return dict(DEFAULT_ALLOCATIONS)

        normalized = {}
        for name in DEFAULT_ALLOCATIONS:
            value = allocations[name]
            if isinstance(value, bool):
                return dict(DEFAULT_ALLOCATIONS)
            if isinstance(value, str):
                value = int(value)
            if not isinstance(value, int) or not 1 <= value <= 100:
                return dict(DEFAULT_ALLOCATIONS)
            normalized[name] = value

        if sum(normalized.values()) != 100:
            return dict(DEFAULT_ALLOCATIONS)
        return normalized
    except Exception:
        return dict(DEFAULT_ALLOCATIONS)


def weighted_pick(
    candidates: list[dict], allocations: dict, rng: random.Random
) -> dict | None:
    """Select one candidate using per-profile allocation weights."""
    tagged: dict[str, list[dict]] = {profile: [] for profile in allocations}
    neutral: list[dict] = []

    for candidate in candidates:
        profile = profile_from_labels(candidate.get("labels"))
        if profile in tagged:
            tagged[profile].append(candidate)
        else:
            neutral.append(candidate)

    if not any(tagged.values()):
        # Neutral work is never mixed into a profile's allocation share. The
        # neutral bucket is a last-resort fallback only when the board has no
        # profile-labelled candidate at all, and the result says so.
        if not neutral:
            return None
        picked = dict(
            rng.choices(
                neutral,
                weights=[_NEUTRAL_BUCKET_WEIGHT] * len(neutral),
                k=1,
            )[0]
        )
        picked.update(
            neutral_fallback=True,
            used_neutral_bucket=True,
            weighted=False,
            fallback_reason="no_profile_labelled_candidates",
        )
        return picked

    pool: list[dict] = []
    weights: list[float] = []

    for profile, profile_candidates in tagged.items():
        if profile_candidates:
            pool.extend(profile_candidates)
            weights.extend(
                [allocations[profile] / len(profile_candidates)]
                * len(profile_candidates)
            )

    return rng.choices(pool, weights=weights, k=1)[0]


# Legacy -> new status mapping (COM-647). Identity for the six legacy states:
# the standardization ADDED Pending/Ready/Blocked without renaming any state,
# so no story actually changes status — this map documents that and lets us
# normalize any legacy status a story might still carry.
LEGACY_STATE_MAP: dict[str, str] = {
    BACKLOG_STATE: BACKLOG_STATE,
    TODO_STATE: TODO_STATE,
    IN_PROGRESS_STATE: IN_PROGRESS_STATE,
    DONE_STATE: DONE_STATE,
    CANCELED_STATE: CANCELED_STATE,
    ARCHIVED_STATE: ARCHIVED_STATE,
}

_TEMPLATE_SECTIONS: list[tuple[str, str]] = [
    ("context", "## 1. Context"),
    ("acceptance_criteria", "## 2. Acceptance Criteria"),
    ("test_plan", "## 3. Test Plan"),
    ("definition_of_done", "## 4. Definition of Done"),
    ("dependencies", "## 5. Dependencies"),
]

_PRIORITY_LABELS = {0: "None", 1: "Urgent", 2: "High", 3: "Medium", 4: "Low"}

_AGENT_VALUES = {"homelab", "macbook", "other"}
_AGENT_TIMESTAMP_FIELDS = {
    "picked_by_agent": "picked_at",
    "finished_by_agent": "finished_at",
}
_ATTRIBUTION_FIELDS = (*_AGENT_TIMESTAMP_FIELDS, *_AGENT_TIMESTAMP_FIELDS.values())
_SPEC_ENRICHMENT_FIELDS = (*_ATTRIBUTION_FIELDS, "acceptance_criteria")
# Backfill sentinel when attribution exists but no historical timestamp is available.
UNKNOWN_ATTRIBUTION_TIMESTAMP = "1970-01-01T00:00:00Z"


def build_attribution_fields(
    field: str, value: str | None, timestamp: str | None = None
) -> dict:
    if field not in _AGENT_TIMESTAMP_FIELDS or value not in _AGENT_VALUES:
        return {}
    return {field: value, _AGENT_TIMESTAMP_FIELDS[field]: timestamp or _now_iso()}


def build_state_attribution_fields(
    state_name: str, agent: str | None, timestamp: str | None = None
) -> dict:
    state = normalize_state(state_name)
    if agent not in _AGENT_VALUES:
        return {}
    if state == IN_PROGRESS_STATE:
        return build_attribution_fields("picked_by_agent", agent, timestamp)
    if state in {DONE_STATE, CANCELED_STATE, ARCHIVED_STATE}:
        return build_attribution_fields("finished_by_agent", agent, timestamp)
    return {}


async def get_backlog(*, compact: bool = False) -> list[dict]:
    """Fetch the backlog, enriched with agent attribution from Clio specs."""
    items = (
        await _store_get_backlog(compact=True)
        if compact
        else await _store_get_backlog()
    )
    if not items:
        return items
    try:
        agent_map = await _agent_attribution_map()
    except Exception as exc:  # noqa: BLE001 — enrichment is best-effort
        logger.warning("po: failed to load agent attribution: %s", exc)
        agent_map = {}
    for item in items:
        attribution = agent_map.get(item.get("identifier"))
        if attribution:
            item.update(
                {field: attribution.get(field) for field in _ATTRIBUTION_FIELDS}
            )
            criteria = attribution.get("acceptance_criteria")
            if isinstance(criteria, str) and criteria.strip():
                item["acceptance_criteria"] = criteria.strip()
        if not item.get("acceptance_criteria"):
            derived = story_acceptance_criteria(item)
            if isinstance(derived, str) and derived.strip():
                item["acceptance_criteria"] = derived.strip()
    return items


async def recent_activity(limit: int = 10) -> dict:
    """Return the latest attributed stories, ordered by most recent event."""
    try:
        limit = max(1, min(50, int(limit)))
    except (TypeError, ValueError, OverflowError):
        limit = 10

    def latest_event(item: dict) -> str:
        timestamps = (item.get(field) for field in _AGENT_TIMESTAMP_FIELDS.values())
        return (
            max((ts for ts in timestamps if isinstance(ts, str) and ts), default="")
            or item.get("completed_at")
            or item.get("started_at")
            or ""
        )

    stories = [
        item
        for item in await get_backlog()
        if any(item.get(field) for field in _ATTRIBUTION_FIELDS)
    ]
    stories.sort(key=lambda item: item["identifier"])
    stories.sort(key=latest_event, reverse=True)

    items = []
    for story in stories[:limit]:
        picked_at = story.get("picked_at") or None
        finished_at = story.get("finished_at") or None
        picked_by = story.get("picked_by_agent")
        finished_by = story.get("finished_by_agent")
        items.append(
            {
                "identifier": story["identifier"],
                "title": story["title"],
                "state": story.get("state"),
                "priority": story.get("priority"),
                "picked_at": picked_at,
                "finished_at": finished_at,
                "picked_by_agent": picked_by,
                "finished_by_agent": finished_by,
                "agent": finished_by or picked_by,
                "event": "finished" if finished_at else "picked" if picked_at else None,
                "url": story.get("url"),
            }
        )
    return {"items": items, "computed_at": _now_iso()}


async def _agent_attribution_map() -> dict[str, dict]:
    """Read all specs items once and map identifiers to attribution and timestamps."""
    result: dict[str, dict] = {}
    for item in await query_items("po", id_prefix="specs:"):
        item_id = item.get("id", "")
        if not item_id.startswith("specs:"):
            continue
        result[item_id[len("specs:") :]] = {
            field: item.get(field) for field in _SPEC_ENRICHMENT_FIELDS
        }
    return result


async def _write_spec_fields(identifier: str, fields: dict) -> None:
    """Atomically set fields on the story's specs item."""
    if not fields:
        return
    try:
        await update_item_fields("po", f"specs:{identifier}", fields)
    except httpx.HTTPError as exc:
        raise UpstreamError(
            f"failed to write story specs for {identifier}: {exc}"
        ) from exc


async def _try_write_spec_fields(identifier: str, fields: dict) -> None:
    try:
        await _write_spec_fields(identifier, fields)
    except Exception as exc:  # noqa: BLE001 — these fields are best-effort
        logger.warning(
            "failed to record %s for %s: %s", ", ".join(fields), identifier, exc
        )


async def _record_agent(
    identifier: str, field: str, value: str | None, timestamp: str | None = None
) -> None:
    """Persist agent attribution and its timestamp together."""
    fields = build_attribution_fields(field, value, timestamp)
    if fields:
        await _try_write_spec_fields(identifier, fields)


async def record_state_attribution(
    identifier: str, state_name: str, agent: str | None, timestamp: str | None = None
) -> dict:
    fields = build_state_attribution_fields(state_name, agent, timestamp)
    if fields:
        await _try_write_spec_fields(identifier, fields)
    return {
        "identifier": identifier,
        "state": normalize_state(state_name),
        "fields": fields,
    }


async def backfill_agent_timestamps() -> dict:
    """Fill missing attribution timestamps without overwriting existing ones."""
    counts = dict.fromkeys(
        (
            "updated",
            "timestamps_filled",
            "skipped_existing",
            "skipped_no_agent",
            "sentinel_count",
            "errors",
        ),
        0,
    )
    pairs = (
        ("picked_by_agent", ("updated_at", "updatedAt", "started_at")),
        ("finished_by_agent", ("updated_at", "updatedAt", "completed_at")),
    )
    for item in await query_items("po", id_prefix="specs:"):
        item_id = item.get("id", "")
        if not item_id.startswith("specs:"):
            continue
        if not any(item.get(field) for field in _AGENT_TIMESTAMP_FIELDS):
            counts["skipped_no_agent"] += 1
            continue
        updates = {}
        for agent_field, fallback_keys in pairs:
            if not item.get(agent_field):
                continue
            timestamp_field = _AGENT_TIMESTAMP_FIELDS[agent_field]
            if item.get(timestamp_field):
                counts["skipped_existing"] += 1
                continue
            candidates = (item.get(key) for key in fallback_keys)
            timestamp = next(
                (ts for ts in candidates if isinstance(ts, str) and ts.strip()), None
            )
            if timestamp is None:
                timestamp = UNKNOWN_ATTRIBUTION_TIMESTAMP
                counts["sentinel_count"] += 1
                logger.warning(
                    "po: backfill %s %s using sentinel %s",
                    item_id,
                    agent_field,
                    timestamp,
                )
            updates[timestamp_field] = timestamp
        if not updates:
            continue
        try:
            await update_item_fields("po", item_id, updates)
        except Exception as exc:  # noqa: BLE001 — continue with the remaining rows
            logger.warning("po: failed to backfill timestamps for %s: %s", item_id, exc)
            counts["errors"] += 1
            continue
        counts["updated"] += 1
        counts["timestamps_filled"] += len(updates)
    return counts


async def backfill_agent_attribution() -> dict:
    """One-off backfill of agent attribution for existing stories.

    macbook-labelled stories are tagged macbook; non-macbook stories that are
    actively worked (Ready/In Progress/Done/Canceled/Archived) are tagged homelab
    (the homelab finisher is the default automated lane); everything else stays null.
    Attribution writes stamp the current time; only the timestamp-only backfill
    preserves existing timestamps on reruns.
    """
    items = await _store_get_backlog()
    macbook: list[str] = []
    homelab: list[str] = []
    ambiguous: list[str] = []
    worked_states = {
        READY_STATE,
        IN_PROGRESS_STATE,
        REVIEW_STATE,
        DONE_STATE,
        CANCELED_STATE,
        ARCHIVED_STATE,
    }
    for item in items:
        identifier = item.get("identifier")
        if not identifier:
            continue
        labels = set(item.get("labels") or [])
        state = item.get("state") or ""
        if "agent:macbook" in labels:
            await _record_agent(identifier, "picked_by_agent", "macbook")
            if state in (DONE_STATE, CANCELED_STATE, ARCHIVED_STATE):
                await _record_agent(identifier, "finished_by_agent", "macbook")
            macbook.append(identifier)
        elif state in worked_states:
            await _record_agent(identifier, "picked_by_agent", "homelab")
            if state in (DONE_STATE, CANCELED_STATE, ARCHIVED_STATE):
                await _record_agent(identifier, "finished_by_agent", "homelab")
            homelab.append(identifier)
        else:
            ambiguous.append(identifier)
    try:
        timestamp_summary = await backfill_agent_timestamps()
    except (
        Exception
    ) as exc:  # noqa: BLE001 — attribution backfill still returns its summary
        logger.warning("po: agent timestamp backfill failed: %s", exc)
        timestamp_summary = {}
    return {
        "macbook_count": len(macbook),
        "homelab_count": len(homelab),
        "ambiguous_count": len(ambiguous),
        "macbook": macbook,
        "homelab": homelab,
        "ambiguous": ambiguous,
        "timestamps": timestamp_summary,
        "timestamps_filled": timestamp_summary.get("timestamps_filled", 0),
    }


async def _audit(
    action_type: str,
    identifier: str,
    detail: str = "",
    *,
    timestamp: str | None = None,
    event_id: str | None = None,
) -> None:
    try:
        await put_item(
            "actions",
            event_id or f"story-{uuid.uuid4().hex[:12]}",
            action_type=action_type,
            target=identifier,
            message=detail,
            success=True,
            actor="admin",
            created_at=timestamp or datetime.now(timezone.utc).isoformat(),
        )
    except Exception as exc:
        logger.warning(
            "failed to audit story action %s for %s: %s", action_type, identifier, exc
        )


async def _ensure_editable(identifier: str) -> dict:
    """Fetch a story and raise UpstreamError if it is in a terminal (Done/Canceled) state."""
    story = await get_issue(identifier)
    if not story.get("title"):
        raise UpstreamError(f"story {identifier} not found")
    state = normalize_state(story.get("state"))
    if state in _DONE_STATES:
        raise UpstreamError(f"story {identifier} is {state}; not editable")
    return story


def _is_ux_story(item: dict, feature_map: dict | None = None) -> bool:
    try:
        identifier = item.get("identifier")
        feature = (feature_map or {}).get(identifier)
        if isinstance(feature, str) and (
            feature.strip() == "UX Designer"
            or match_feature(feature.strip()) == "UX Designer"
        ):
            return True
        if str(item.get("title") or "").strip().upper().startswith("UX:"):
            return True
        try:
            from ux_story_generator import is_ux_story

            if is_ux_story(item):
                return True
        except Exception:
            pass
        return any(
            str(label).strip().casefold() == "ux"
            for label in (item.get("labels") or [])
        )
    except Exception as exc:
        logger.debug("po: could not classify UX story: %s", exc)
        return False


async def _load_story_features_fail_soft() -> dict:
    try:
        features = await list_story_features()
        return features if isinstance(features, dict) else {}
    except Exception as exc:
        logger.warning(
            "po: failed to load story features for UX-first ordering: %s", exc
        )
        return {}


def _order_ux_first(active: list[dict], feature_map: dict | None = None) -> list[dict]:
    return sorted(active, key=lambda s: 0 if _is_ux_story(s, feature_map) else 1)


def _active_stories(items: list[dict], feature_map: dict | None = None) -> list[dict]:
    """Filter to actionable stories, excluding only epics and unpickable states.

    An item is an "epic" (a container, not pickable work) only when its
    identifier is referenced as the ``parent`` of some OTHER item (i.e. it has
    children). Everything else — children-of-epics AND standalone leaves (no
    parent, no children) — is actionable and included, unless its state is
    unpickable (Done/Canceled/Duplicate/Archived/Blocked).

    A fail-soft data-hygiene warning surfaces childless items (no parent, no
    children) that may actually be empty epic containers, but they are still
    included (no new state is introduced).
    """
    parent_ids = {i.get("parent") for i in items if i.get("parent")}
    stories = []
    childless = []
    for item in items:
        identifier = item.get("identifier")
        state = item.get("state") or ""
        if identifier in parent_ids:
            continue  # epic (has children) — not a pickable story
        if state in _UNPICKABLE_STATES:
            continue
        if not item.get("parent"):
            childless.append(identifier)
        stories.append(item)

    if childless:
        logger.warning(
            "%d childless stories surfaced as pickable (no parent and no children — may be empty epics): %s",
            len(childless),
            ", ".join(childless),
        )

    stories.sort(
        key=lambda s: (
            0 if _is_ux_story(s, feature_map) else 1,
            s.get("priority") if s.get("priority") is not None else 99,
            s.get("identifier") or "",
        )
    )
    return stories


def _coding_pickup_stories(items: list[dict]) -> list[dict]:
    """Keep only stories eligible for the coding-pickup gate (Ready only).

    Unlike ``_active_stories`` (which also backs proposal/focus/drift functions
    that need the full non-terminal backlog), the coding-pickup gate fails
    closed: a story whose state is missing or None is never treated as Ready.
    """
    ready = [
        item for item in items if (item.get("state") or "") in CODING_PICKUP_STATES
    ]
    excluded = len(items) - len(ready)
    if excluded > 0:
        logger.info("po: excluded %d non-Ready coding pickup candidates", excluded)
    return ready


def _structure_compliant_stories(
    items: list[dict], children_by_parent: dict[str, list[dict]]
) -> list[dict]:
    """Keep only stories that pass structural validation."""
    return [
        item
        for item in items
        if validate_story_structure(
            item,
            sub_stories=children_by_parent.get(
                (item.get("identifier") or "").strip(), []
            ),
            acceptance_criteria=story_acceptance_criteria(item),
        ).compliant
    ]


def _backlog_text(items: list[dict]) -> str:
    lines = []
    for s in items:
        pri = s.get("priority")
        label = _PRIORITY_LABELS.get(pri if isinstance(pri, int) else -1, "?")
        epic = s.get("parent") or "—"
        lines.append(
            f"- [{label}] {s.get('identifier')} — {s.get('title')} (epic {epic})"
        )
    return "\n".join(lines)


# Common verbs/filler dropped before comparing proposal vs existing titles,
# so "Build scope update API" and "Add scope update API endpoints" match.
_TITLE_STOPWORDS = {
    "a",
    "an",
    "the",
    "add",
    "build",
    "create",
    "implement",
    "make",
    "for",
    "to",
    "of",
    "and",
    "with",
    "in",
    "on",
    "new",
    "via",
    "using",
    "from",
    "into",
    "that",
    "this",
    "so",
    "as",
    "per",
    "by",
    "at",
    "or",
}

_DUPLICATE_SCORE_THRESHOLD = 0.5
_MIN_SHARED_TOKENS = 2


def _normalize_title_tokens(title: str) -> set[str]:
    """Lowercase alphanumeric tokens of a title, minus common filler verbs."""
    words = re.findall(r"[a-z0-9]+", (title or "").lower())
    return {w for w in words if w not in _TITLE_STOPWORDS and len(w) > 1}


async def find_duplicate_stories(
    title: str, description: str = "", limit: int = 5
) -> dict:
    """Find ranked backlog stories that substantially overlap a draft story.

    Uses both token overlap scoring and fuzzy matching (Jaccard similarity,
    substring containment) to detect duplicates.
    """
    from duplicate_detector import find_similar_titles

    # Get all backlog stories
    backlog = await get_backlog()
    existing_titles = [item.get("title") for item in backlog if item.get("title")]

    # Use the fuzzy detector for better matching
    fuzzy_matches = find_similar_titles(
        title, existing_titles, threshold=0.4, max_results=limit * 2
    )

    # Also do token-based scoring for description overlap
    proposed = _normalize_title_tokens(f"{title} {description}")
    title_to_item = {item.get("title"): item for item in backlog if item.get("title")}

    scored = []
    seen_identifiers = set()

    # Process fuzzy matches first (they have better title matching)
    for match in fuzzy_matches:
        item = title_to_item.get(match["title"])
        if not item or item.get("identifier") in seen_identifiers:
            continue

        # Calculate token overlap score for description
        item_title = item.get("title")
        existing = _normalize_title_tokens(
            f"{item_title} {item.get('description') or ''}"
        )
        token_score = 0.0
        if len(proposed) >= _MIN_SHARED_TOKENS and len(existing) >= _MIN_SHARED_TOKENS:
            shared = proposed & existing
            if len(shared) >= _MIN_SHARED_TOKENS:
                token_score = round(len(shared) / min(len(proposed), len(existing)), 3)

        # Combine scores: fuzzy similarity is primary, token overlap is secondary
        combined_score = max(match["similarity"], token_score)

        if combined_score >= _DUPLICATE_SCORE_THRESHOLD:
            scored.append(
                {
                    "identifier": item.get("identifier"),
                    "title": item.get("title"),
                    "state": item.get("state") or "",
                    "priority": item.get("priority"),
                    "url": item.get("url"),
                    "score": combined_score,
                    "similarity": match["similarity"],
                    "reason": match["reason"],
                }
            )
            seen_identifiers.add(item.get("identifier"))

    # Also check token-based matches that might have been missed
    for item in backlog:
        item_title = item.get("title")
        if not item_title or item.get("identifier") in seen_identifiers:
            continue

        existing = _normalize_title_tokens(
            f"{item_title} {item.get('description') or ''}"
        )
        if len(existing) < _MIN_SHARED_TOKENS:
            continue
        shared = proposed & existing
        if len(shared) < _MIN_SHARED_TOKENS:
            continue
        score = round(len(shared) / min(len(proposed), len(existing)), 3)
        if score < _DUPLICATE_SCORE_THRESHOLD:
            continue

        scored.append(
            {
                "identifier": item.get("identifier"),
                "title": item.get("title"),
                "state": item.get("state") or "",
                "priority": item.get("priority"),
                "url": item.get("url"),
                "score": score,
                "similarity": score,
                "reason": "token_overlap",
            }
        )
        seen_identifiers.add(item.get("identifier"))

    scored.sort(key=lambda item: (-item["score"], item.get("identifier") or ""))
    return {"suggestions": scored[:limit]}


def _is_duplicate_title(
    title: str, existing_titles: list[str], threshold: float = 0.6
) -> bool:
    """True when the title's significant tokens are largely covered by an existing title.

    Overlap = shared tokens / min(|proposed|, |existing|) over the non-stopword tokens.
    A proposal is a duplicate when >= threshold of the smaller title's tokens match,
    and at least 2 significant tokens are shared (guards against trivial one-word hits).
    """
    proposed = _normalize_title_tokens(title)
    if len(proposed) < 2:
        return False
    for existing in existing_titles:
        existing_tokens = _normalize_title_tokens(existing)
        if len(existing_tokens) < 2:
            continue
        shared = len(proposed & existing_tokens)
        if (
            shared >= 2
            and shared / min(len(proposed), len(existing_tokens)) >= threshold
        ):
            return True
    return False


def _existing_titles(backlog: list[dict]) -> list[str]:
    """All story titles in the backlog (any state, incl. Done) — for dedup."""
    return [s.get("title") or "" for s in backlog if s.get("title")]


def _existing_titles_text(backlog: list[dict], cap: int = 120) -> str:
    """Compact one-line-per-story list (all states) to show the LLM what already exists."""
    rows = [
        f"- [{s.get('state') or '?'}] {s.get('title')}"
        for s in backlog
        if s.get("title")
    ]
    return "\n".join(rows[:cap])


async def _load_story_template(template_id: str | None) -> dict:
    try:
        return (
            await story_templates.get_template(
                template_id or story_templates.DEFAULT_TEMPLATE_ID
            )
            or {}
        )
    except Exception as exc:  # noqa: BLE001 — generation can use the wiki instead
        logger.warning("failed to fetch story template %r: %s", template_id, exc)
        return {}


async def _story_template_text(
    template_id: str | None = None, *, template: dict | None = None
) -> str:
    """Use the versioned template, falling back to the wiki."""
    if template is None:
        template = await _load_story_template(template_id)
    content = (template.get("content") or "").strip()
    if content:
        return content
    try:
        article = await get_article("pm-story-template")
        return article.get("content", "")
    except (
        Exception
    ) as exc:  # noqa: BLE001 — story creation must work without the template
        logger.warning("failed to fetch product management story template: %s", exc)
        return ""


async def _record_story_template_use(
    template_id: str | None = None,
    *,
    source: str = "suggested_story",
    template: dict | None = None,
) -> dict:
    template_id = template_id or story_templates.DEFAULT_TEMPLATE_ID
    try:
        await story_templates.record_template_use(template_id, source=source)
        if template is None:
            template = await story_templates.get_template(template_id)
    except Exception as exc:  # noqa: BLE001 — analytics must not block generation
        logger.warning(
            "failed to record story template use for %r: %s", template_id, exc
        )
        template = None
    used = template if template and (template.get("content") or "").strip() else {}
    return {
        "template_id": template_id,
        "template_version": used.get("version"),
        "template_version_id": used.get("version_id"),
    }


async def _order_focus_first(
    active: list[dict],
    feature_map: dict | None = None,
    focus_override: str | None = None,
    focus_feature_override: str | None = None,
) -> tuple[list[dict], bool, str | None]:
    """Reorder stories matching the active focus feature first within each UX group.

    Returns (ordered_stories, focus_mapped, feature). focus_mapped is False when an active
    focus could not be resolved to a canonical feature (explicit feature, then
    alias/substring match, then fallback to no reordering).
    """
    try:
        focus = focus_override or await get_active_focus_area()
    except Exception:
        focus = None
    if not focus:
        return active, True, None
    feature = focus_feature_override or await _focus_feature_fail_soft(focus)
    if not feature:
        logger.warning("active focus %r did not map to a canonical feature", focus)
        return active, False, None
    features = (
        await _load_story_features_fail_soft() if feature_map is None else feature_map
    )
    return (
        sorted(
            active,
            key=lambda s: (
                0 if _is_ux_story(s, features) else 1,
                0 if features.get(str(s.get("identifier"))) == feature else 1,
            ),
        ),
        True,
        feature,
    )


def _recommended_identifier(recommendation: str) -> str | None:
    """Extract the first COM-<digits> id from the recommendation text, or None."""
    match = re.search(r"COM-\d+", recommendation or "")
    return match.group(0) if match else None


def build_pick_reason(
    *,
    ready_only: bool,
    allocation_weighted: bool,
    sequencing_conflict: bool,
    ux_first: bool = False,
) -> str:
    """Summarize the rules behind a coding pickup without using LLM prose."""
    if not ready_only:
        return ""
    reasons = ["Only unstarted Ready story"]
    if ux_first:
        reasons.append("UX story prioritized")
    reasons.append(
        "weighted by profile allocation"
        if allocation_weighted
        else "ranked by priority and LLM recommendation"
    )
    reasons.append(
        "sequencing conflict flagged"
        if sequencing_conflict
        else "no sequencing conflict"
    )
    return "; ".join(reasons)


def _age_days(created_at: str | None) -> int | None:
    """Return the story's age in whole days, or None for an invalid timestamp."""
    if not created_at:
        return None
    if created_at.endswith("Z"):
        created_at = created_at[:-1] + "+00:00"
    try:
        created = datetime.fromisoformat(created_at)
    except ValueError:
        return None
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    return max(0, (datetime.now(timezone.utc) - created).days)


async def _focus_feature_fail_soft(focus: str | None = None) -> str | None:
    """Resolve the active focus to a canonical feature, if available."""
    try:
        focus = focus or await get_active_focus_area()
        if not focus:
            return None
        try:
            feature = await get_active_focus_feature(focus)
        except Exception as exc:  # noqa: BLE001 - fall back to matching the focus area
            logger.warning("po: failed to look up explicit focus feature: %s", exc)
            feature = None
        return feature or match_feature(focus)
    except Exception as exc:  # noqa: BLE001 - focus is optional
        logger.warning("po: failed to resolve active focus feature: %s", exc)
        return None


async def _active_profile_feature_set(context: dict) -> set[str]:
    focus = context.get("focus")
    feature = context.get("focus_feature")
    if focus and not feature:
        feature = await _focus_feature_fail_soft(focus)
    features = {feature} if feature else set()
    for entry in context.get("in_scope", []):
        if isinstance(entry, str) and not entry.lstrip().casefold().startswith(
            ("route:", "param:")
        ):
            if matched := match_feature(entry):
                features.add(matched)
    return features


def _filter_for_active_profile(
    items: list[dict], active_profile: str | None
) -> list[dict]:
    if not active_profile:
        return items
    return [
        item
        for item in items
        if profile_from_labels(item.get("labels")) in (None, active_profile)
    ]


def _prioritize_profile_features(
    items: list[dict], feature_map: dict | None, profile_features: set[str]
) -> list[dict]:
    if not profile_features or not isinstance(feature_map, dict):
        return items
    return sorted(
        items,
        key=lambda item: feature_map.get(item.get("identifier"))
        not in profile_features,
    )


def build_ranking_factors(
    story: dict,
    *,
    feature_map: dict | None,
    started_ids: set[str],
    allocations: dict,
    focus_feature: str | None,
    ux: bool,
) -> dict:
    """Describe the ranking signals for a Ready coding-pickup story."""
    parent = story.get("parent")
    profile = profile_from_labels(story.get("labels"))
    return {
        "ux": ux,
        "focus_match": bool(
            focus_feature
            and isinstance(feature_map, dict)
            and feature_map.get(story.get("identifier")) == focus_feature
        ),
        "started_main_story": bool(parent and parent in started_ids),
        "ready": True,
        "profile": profile,
        "allocation_weight": allocations.get(profile) if profile else None,
        "age_days": _age_days(story.get("created_at")),
    }


def _analysis_is_truncated(analysis: dict | None) -> bool:
    if isinstance(analysis, dict):
        return bool(analysis.get("analysis_truncated", False))
    return False


async def _analysis_for_story_counted(story: dict) -> dict | None:
    """Count calls per refresh and warn past the budget without raising.

    Large snapshot refreshes still complete.
    """
    global _analysis_refresh_calls
    _analysis_refresh_calls += 1
    if _analysis_refresh_calls > ANALYSIS_TOP_N:
        logger.warning(
            "po: analysis_for_story called %d times in one refresh (budget %d)",
            _analysis_refresh_calls,
            ANALYSIS_TOP_N,
        )
    try:
        return await analysis_for_story(story)
    except Exception as exc:
        logger.warning(
            "po: analysis_for_story failed for %s: %s", story.get("identifier"), exc
        )
        return None


def _suggested_profile_fields(story: dict, feature_map: dict[str, str]) -> dict:
    proposal = profile_suggestion(story, feature_map.get(story.get("identifier")))
    return {
        "profile": proposal["profile"],
        "suggested_profile": proposal["suggested_profile"],
        "profile_source": proposal["source"],
        "profile_explicit": proposal["explicit"],
    }


async def suggest_next(
    limit: int = ANALYSIS_TOP_N,
    user_id: str = "default",
    rng: "random.Random | None" = None,
) -> dict:
    """Suggest the next story to pick up, with LLM reasoning."""
    reset_analysis_call_count()
    profile_info = await _active_profile_context_fail_soft()
    active_profile = profile_info.get("profile") if profile_info.get("exists") else None
    profile_focus = profile_info.get("focus")
    profile_features = await _active_profile_feature_set(profile_info)
    backlog = await get_backlog()
    feature_map = await _load_story_features_fail_soft()
    started_ids = _started_main_story_ids(backlog)
    active = _active_stories(backlog, feature_map)
    children_by_parent, _ = _readiness_links(backlog)
    active = _structure_compliant_stories(active, children_by_parent)
    active = _coding_pickup_stories(active)
    active = _filter_for_active_profile(active, active_profile)
    active = _order_ux_first(active, feature_map)
    active, focus_mapped, focus_feature = await _order_focus_first(
        active,
        feature_map=feature_map,
        focus_override=profile_focus,
        focus_feature_override=(
            profile_info.get("focus_feature") if profile_focus else None
        ),
    )
    active = _prioritize_started_main_children(active, backlog, started_ids=started_ids)
    active = _prioritize_nearly_done_epics(active, backlog)
    active = _prioritize_profile_features(active, feature_map, profile_features)
    total_available = len(active)
    active = active[:limit]
    backlog_truncated = total_available > limit
    ux_stories = [s for s in active if _is_ux_story(s, feature_map)]
    has_ux = bool(ux_stories)
    ux_ids = {s["identifier"] for s in ux_stories}
    if not active:
        await profile_guardrails.capture_agent_run(
            "product-owner",
            active_profile or "",
            focus=profile_focus,
            focus_feature=profile_info.get("focus_feature"),
            focus_source="profile" if profile_focus else "fallback",
        )
        return {
            "recommendation": "No unstarted stories in the backlog.",
            "backlog": [],
            "oracle_focus": profile_focus or "",
            "focus_mapped": focus_mapped,
            "backlog_truncated": False,
            "total_available": 0,
            "pick_reason": "",
            "allocation_weighted": False,
            "ready_only": False,
            "sequencing_conflict": False,
        }

    analysis_stories = active[:ANALYSIS_TOP_N]
    if len(active) > ANALYSIS_TOP_N:
        logger.info(
            "po: code analysis truncated to top %d of %d ranked stories",
            ANALYSIS_TOP_N,
            len(active),
        )
    analyses: dict[str, dict | None] = {}
    for s in analysis_stories:
        story_id = s["identifier"]
        analysis = await _analysis_for_story_counted(s)
        if analysis is not None and not isinstance(analysis, dict):
            logger.warning("po: ignoring non-dict analysis for story %s", story_id)
            analysis = None
        analyses[story_id] = analysis

    analysis_block = "\n".join(
        f"- {s.get('identifier')}: "
        f"{analysis_line(analyses.get(s.get('identifier'))) or '(no code analysis)'}"
        for s in analysis_stories
    )

    oracle_focus_text = profile_focus or ""
    if not profile_focus:
        try:
            oracle_focus_text = (await oracle_focus()).get("focus", "")
        except Exception as exc:
            logger.error("po: oracle_focus failed, using empty focus: %s", exc)

    effective_focus = profile_focus or await get_focus(
        user_id, profile_context=profile_info
    )
    oracle_line = (
        f" The business focus (from the Oracle) is: {oracle_focus_text}. Align the recommendation with it."
        if oracle_focus_text
        else ""
    )
    ux_line = (
        " UX-first rule (owner directive): a pickable UX story is in the list; "
        "prefer the UX story and recommend it ahead of any feature story."
        if has_ux
        else ""
    )
    main_story_line = (
        " Main-story sequencing rule: a started main story (its children are "
        "already In Progress or Ready) must be finished end-to-end first; "
        "prefer the remaining children of such a main story before starting a "
        "different main story or a standalone story."
        if started_ids
        else ""
    )
    prompt = (
        "You are a product owner for the Complete Automate platform."
        f"{_focus_line(effective_focus)}"
        f"{oracle_line}"
        " Here are the highest-priority unstarted stories in the backlog:\n\n"
        f"{_backlog_text(active)}\n\n"
        "Code-analysis signal per story (affected files / risk / effort) from the Code "
        "Analyst (Apollo) — use it as an input for sequencing, never re-decide "
        "code-level details:\n\n"
        f"{analysis_block}\n\n"
        "Recommend which story to pick up next and why, in 2-3 sentences. Consider "
        "priority, dependencies, build sequencing, and alignment with the focus area; "
        "prefer stories with a smaller blast radius (fewer affected files) and lower risk. "
        "Reference story identifiers. "
        f"{_PO_SCOPE_RULE}"
        f"{ux_line}"
        f"{main_story_line}"
    )
    recommendation = await _generate_text_with_lessons(prompt)
    excluded_recommendation = False
    if active_profile:
        referenced_ids = set(re.findall(r"\bCOM-[\w-]+\b", recommendation or ""))
        excluded_recommendation = any(
            story.get("identifier") in referenced_ids
            and profile_from_labels(story.get("labels")) not in (None, active_profile)
            for story in backlog
        )

    if rng is None:
        rng = random.Random()
    try:
        allocations = _normalize_allocations(await get_allocations())
    except Exception as exc:  # noqa: BLE001 — fail-soft, PO still works
        logger.error(
            "po: get_allocations failed, falling back to unweighted selection: %s", exc
        )
        allocations = {}
    else:
        logger.info("po: using scope profile allocations: %s", allocations)

    backlog_out = [
        {
            "identifier": s.get("identifier"),
            "title": s.get("title"),
            "labels": s.get("labels") or [],
            "priority": s.get("priority"),
            "epic": s.get("parent"),
            "agent": s.get("finished_by_agent") or s.get("picked_by_agent"),
            "analysis": analyses.get(s.get("identifier")),
            "analysis_summary": analysis_line(analyses.get(s.get("identifier"))),
            "analysis_truncated": ranked_index >= ANALYSIS_TOP_N
            or _analysis_is_truncated(analyses.get(s.get("identifier"))),
            **_suggested_profile_fields(s, feature_map),
            "factors": build_ranking_factors(
                s,
                feature_map=feature_map,
                started_ids=started_ids,
                allocations=allocations,
                focus_feature=focus_feature,
                ux=(s.get("identifier") in ux_ids),
            ),
        }
        for ranked_index, s in enumerate(active)
    ]
    weighted = (
        weighted_pick(ux_stories if has_ux else active, allocations, rng)
        if allocations
        else None
    )
    neutral_fallback = bool(weighted and weighted.get("neutral_fallback"))
    if neutral_fallback:
        weighted = None
    if weighted is not None:
        weighted_id = weighted.get("identifier")
        for index, story in enumerate(backlog_out):
            if story.get("identifier") == weighted_id:
                backlog_out.insert(0, backlog_out.pop(index))
                break
    elif not has_ux and not excluded_recommendation:
        recommended_identifier = _recommended_identifier(recommendation)
        if recommended_identifier:
            for index, story in enumerate(backlog_out):
                if story.get("identifier") == recommended_identifier:
                    backlog_out.insert(0, backlog_out.pop(index))
                    break
    allocation_weighted = weighted is not None
    selected = backlog_out[0] if backlog_out else None
    if selected:
        if excluded_recommendation:
            recommendation = (
                f"Recommend {selected['identifier']} from the ranked backlog."
            )
        selected_profile = profile_from_labels(selected.get("labels"))
        if selected_profile:
            try:
                await record_profile_usage(selected_profile, "po_pick")
            except Exception as exc:  # noqa: BLE001 — telemetry is best-effort
                logger.error("po: scope profile usage recording failed: %s", exc)
            else:
                logger.info(
                    "po: recorded po_pick usage for profile %s", selected_profile
                )
    ux_identifiers = {s.get("identifier") for s in ux_stories}
    ux_first = bool(selected and selected.get("identifier") in ux_identifiers)
    selected_parent = selected.get("epic") if selected else None
    sequencing_conflict = (
        bool(started_ids)
        and selected is not None
        and selected_parent not in started_ids
    )
    ready_only = bool(backlog_out)
    pick_reason = build_pick_reason(
        ready_only=ready_only,
        allocation_weighted=allocation_weighted,
        sequencing_conflict=sequencing_conflict,
        ux_first=ux_first,
    )
    await profile_guardrails.capture_agent_run(
        "product-owner",
        active_profile or "",
        focus=profile_focus or effective_focus,
        focus_feature=profile_info.get("focus_feature"),
        focus_source="profile" if profile_focus else "fallback",
    )
    return {
        "recommendation": recommendation,
        "backlog": backlog_out,
        "oracle_focus": oracle_focus_text,
        "focus_mapped": focus_mapped,
        "backlog_truncated": backlog_truncated,
        "total_available": total_available,
        "pick_reason": pick_reason,
        "allocation_weighted": allocation_weighted,
        "neutral_fallback": neutral_fallback,
        "ready_only": ready_only,
        "sequencing_conflict": sequencing_conflict,
    }


async def pending_oracle_approvals() -> list[dict]:
    """Return Oracle proposals awaiting approval."""
    return [
        proposal
        for proposal in await list_proposals()
        if proposal.get("status") == "pending"
    ]


async def suggest_improvements(user_id: str = "default") -> dict:
    """Propose improvements (features/fixes/doc gaps) from the backlog. Propose-only."""
    backlog = await get_backlog()
    active = _active_stories(backlog)
    existing_titles = _existing_titles(backlog)

    prompt = (
        "You are a product owner for the Complete Automate platform (admin dashboard + "
        "microservices + homelab)."
        f"{_focus_line(await get_focus(user_id))}"
        " Here is the current active backlog:\n\n"
        f"{_backlog_text(active[:20])}\n\n"
        "Here are ALL existing stories (any state, including Done) — do NOT propose "
        "anything that duplicates or closely restates any of these; propose only "
        "genuinely NEW gaps:\n\n"
        f"{_existing_titles_text(backlog)}\n\n"
        "Propose 3-5 concrete improvements: new features, fixes, or documentation gaps "
        "aligned with the focus area. "
        f"{_PO_SCOPE_RULE}\n\n"
        'Respond with ONLY a JSON array of objects, each with "title" (short), '
        '"description" (1-2 sentences), "priority" (2=High, 3=Medium, 4=Low), and '
        '"planning_benefit" (a concrete, measurable admin planning outcome, such as '
        '"cuts triage steps from 10 to 5", "faster triage", or "clearer roadmap visibility"). '
        "Example:\n"
        '[{"title":"Add data freshness indicators","description":"Show per-widget timestamps so stale metrics are distinguishable from outages.","priority":3,"planning_benefit":"cuts triage steps from 10 to 5"}]'
    )
    text = await _generate_text_with_lessons(prompt)
    proposals = _parse_improvements(text)
    # Programmatic dedup: drop any proposal that overlaps an existing story title.
    deduped = [
        p
        for p in proposals
        if not _is_duplicate_title(p.get("title", ""), existing_titles)
    ]
    return {"improvements": deduped}


def _format_review_block(review: dict) -> str:
    if not review:
        return ""

    lines = ["## Apollo review"]
    ui_suggestions = review.get("ui_suggestions")
    if isinstance(ui_suggestions, list) and ui_suggestions:
        lines.extend(["", "**UI/UX suggestions:**"])
        lines.extend(f"- {suggestion}" for suggestion in ui_suggestions)

    technical_suggestions = review.get("technical_suggestions")
    if isinstance(technical_suggestions, list) and technical_suggestions:
        lines.extend(["", "**Technical suggestions:**"])
        lines.extend(f"- {suggestion}" for suggestion in technical_suggestions)

    component_suggestions = review.get("component_suggestions")
    if isinstance(component_suggestions, list) and component_suggestions:
        lines.extend(["", "**Component suggestions:**"])
        lines.extend(f"- {suggestion}" for suggestion in component_suggestions)

    lines.extend(
        [
            "",
            f"**Feasibility:** {review.get('feasibility') or 'medium'}",
            f"**Risk:** {review.get('risk') or 'medium'}",
        ]
    )
    if review.get("test_strategy"):
        lines.append(f"**Test strategy:** {review['test_strategy']}")
    if review.get("notes"):
        lines.append(f"**Notes:** {review['notes']}")
    if review.get("planning_benefit_quantified") is False:
        lines.append(
            f"**Planning benefit:** {review.get('planning_benefit_warning') or 'not quantified'}"
        )
    return "\n".join(lines)


async def review_and_refine_story(draft: dict) -> dict:
    title = (draft.get("title") or "").strip()
    description = (draft.get("description") or "").strip()
    try:
        review = await review_story(
            {**draft, "title": title, "description": description}
        )
    except Exception as exc:  # noqa: BLE001 — fail-soft on Apollo review
        logger.warning("Apollo review unavailable for draft '%s': %s", title, exc)
        return dict(draft)

    block = _format_review_block(review)
    refined = dict(draft)
    if block.strip():
        refined["description"] = (description + "\n\n" + block).strip()
    return refined


async def suggest_story(
    user_id: str = "default",
    template_id: str | None = None,
    profile: str | None = None,
) -> dict:
    """Propose a new roadmap story derived from the backlog. Propose-only."""
    resolved_profile, profile_context = await _resolve_generation_profile(
        profile, "", "", load_focus=True
    )
    choice = profile_context.get("profile_choice") or {
        "profile": resolved_profile,
        "reason": "explicit profile requested",
        "source": "explicit",
    }
    focus = (profile_context.get("focus") or "").strip()
    profile_line = (
        f"\nTarget profile: {resolved_profile}."
        + (f" Focus for this profile: {focus}." if focus else "")
        if resolved_profile
        else ""
    )
    backlog = await get_backlog()
    active = _active_stories(backlog)
    existing_titles = _existing_titles(backlog)

    template = await _load_story_template(template_id)
    template_text = await _story_template_text(template_id, template=template)
    template_line = (
        f"\n\nFollow this reusable story template when writing the description "
        f"(include each section that applies):\n\n{template_text}\n\n"
        if template_text
        else ""
    )

    prompt = (
        "You are a product owner for the Complete Automate platform (admin dashboard + "
        "microservices + homelab)."
        f"{profile_line}"
        f"{_focus_line(await get_focus(user_id, profile_context=profile_context))}"
        " Here is the current active backlog:\n\n"
        f"{_backlog_text(active[:20])}\n\n"
        "Here are ALL existing stories (any state, including Done) — do NOT propose a "
        "story that duplicates or closely restates any of these; propose only a genuinely NEW gap:\n\n"
        f"{_existing_titles_text(backlog)}\n\n"
        f"{template_line}"
        f"{_STORY_STRUCTURE_RULE}\n\n"
        f"{_PO_SCOPE_RULE}\n\n"
        "Propose ONE new roadmap story aligned with the focus area — a feature or fix that fills a gap in the "
        'backlog. Return ONLY a JSON object with "title" (short and imperative), '
        '"description" (2-4 sentences including acceptance criteria), and '
        '"priority" (1=Urgent, 2=High, 3=Medium, 4=Low).'
    )
    raw = await _generate_text_with_lessons(prompt)
    data = _parse_json_object(raw)
    title = (data.get("title") or "").strip()
    description = (data.get("description") or "").strip()
    if title:
        refined = await review_and_refine_story(
            {"title": title, "description": description}
        )
        description = refined.get("description") or description
    priority = data.get("priority") if isinstance(data.get("priority"), int) else 3
    duplicate = _is_duplicate_title(title, existing_titles) if title else False
    template_metadata = (
        await _record_story_template_use(template_id, template=template)
        if title
        else {
            "template_id": template_id or story_templates.DEFAULT_TEMPLATE_ID,
            "template_version": None,
            "template_version_id": None,
        }
    )
    return {
        "title": title,
        "description": description,
        "profile": resolved_profile,
        "profile_choice": choice,
        "priority": priority,
        "duplicate": duplicate,
        **template_metadata,
    }


def _articles_text(articles: list[dict]) -> str:
    lines = []
    for a in articles:
        lines.append(f"# {a.get('id')} — {a.get('title')}\n{a.get('content', '')}")
    return "\n\n".join(lines)


def _parse_improvements(text: str) -> list[dict]:
    """Parse the LLM's JSON array of improvements, falling back to [] on failure."""
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.strip("`").strip()
        if text.lower().startswith("json"):
            text = text[4:].strip()
    try:
        data = json.loads(text)
        if isinstance(data, list):
            return [d for d in data if isinstance(d, dict)]
    except json.JSONDecodeError:
        pass
    return []


def _format_improvements(items: list[dict]) -> str:
    lines = []
    for i, item in enumerate(items, 1):
        pri_val = item.get("priority")
        pri = _PRIORITY_LABELS.get(pri_val if isinstance(pri_val, int) else -1, "?")
        planning_benefit = item.get("planning_benefit")
        benefit = f" — Planning benefit: {planning_benefit}" if planning_benefit else ""
        lines.append(
            f"{i}. **{item.get('title')}** ({pri}) — {item.get('description', '')}{benefit}"
        )
    return "\n".join(lines) if lines else "(no improvements proposed)"


async def detect_drift() -> dict:
    """Detect wiki drift against the backlog. Propose-only — returns findings."""
    articles = await search_articles("complete automate", 5)
    backlog = await get_backlog()
    active = _active_stories(backlog)

    prompt = (
        "You are a documentation reviewer for the Complete Automate platform. "
        "Here are the wiki articles:\n\n"
        f"{_articles_text(articles)}\n\n"
        "And here is the current backlog:\n\n"
        f"{_backlog_text(active[:15])}\n\n"
        "Flag any drift: wiki facts that look stale, services missing from the wiki, "
        "or connections that no longer match the backlog. List each finding as "
        "'ARTICLE — issue -> suggested fix'. If nothing looks stale, say so."
    )
    findings = await _generate_text_with_lessons(prompt)
    return {"findings": findings}


def propose_story_profile(story: dict, feature: str | None = None) -> dict:
    """Propose a profile for a story from explicit labels/title or the feature map.

    Explicit profile labels/title tags always win; the map only proposes for
    untagged stories. Returns feature_classifier.profile_suggestion output.
    """
    return profile_suggestion(story, feature)


async def _quota_creation_choice(title: str = "", description: str = "") -> dict:
    """Choose the creation profile from the stored allocations + 30-day quota."""
    try:
        allocations = _normalize_allocations(await get_allocations())
    except Exception as exc:  # noqa: BLE001 — quota selection is fail-soft
        logger.warning(
            "po: get_allocations failed for creation profile; using defaults: %s", exc
        )
        allocations = dict(DEFAULT_ALLOCATIONS)
    try:
        backlog = await get_backlog()
    except Exception as exc:  # noqa: BLE001 — quota selection is fail-soft
        logger.warning("po: get_backlog failed for creation profile: %s", exc)
        backlog = []
    try:
        return select_creation_profile(backlog, allocations)
    except Exception as exc:  # noqa: BLE001 — never block story creation
        logger.warning("po: quota creation profile selection failed: %s", exc)
        profile = (
            propose_story_profile({"title": title, "description": description}).get(
                "profile"
            )
            or DEFAULT_STORY_PROFILE
        )
        return {
            "profile": profile,
            "reason": "quota selection failed; fell back to feature/default profile",
            "source": "fallback",
        }


async def _profile_context_for_creation(profile: str) -> dict:
    try:
        context = await scope_profiles.get_profile_focus(profile)
        return dict(context) if isinstance(context, dict) else {"profile": profile}
    except Exception as exc:  # noqa: BLE001 — focus context is best-effort
        logger.warning("po: could not load profile focus for %s: %s", profile, exc)
        return {"profile": profile}


async def _resolve_generation_profile(
    profile: str | None,
    title: str,
    description: str = "",
    *,
    load_focus: bool = False,
) -> tuple[str, dict]:
    """Resolve the story profile: explicit wins, else quota-weighted creation.

    The creation profile is chosen from the stored allocation percentages and
    the existing 30-day quota computation (profile furthest below target gets
    the next unit; satisfied/within-tolerance profiles follow allocation
    weights).  The choice and reason ride along in ``context['profile_choice']``.
    """
    if profile is not None:
        if not isinstance(profile, str) or not profile.strip():
            raise ValueError("profile name is required")
        name = profile.strip()
        profile_label(name)
        context = await _profile_context_for_creation(name) if load_focus else {}
        context["profile_choice"] = {
            "profile": name,
            "reason": "explicit profile requested",
            "source": "explicit",
        }
        return name, context
    choice = await _quota_creation_choice(title, description)
    resolved = choice.get("profile") or DEFAULT_STORY_PROFILE
    context = await _profile_context_for_creation(resolved) if load_focus else {}
    context["profile_choice"] = choice
    return resolved, context


async def check_story_duplicates(title: str) -> list[dict]:
    """Check for duplicate or near-duplicate titles in the backlog.

    Returns a list of similar stories with their similarity scores.
    """
    backlog = await get_backlog(compact=True)
    existing_titles = [
        story.get("title", "") for story in backlog if story.get("title")
    ]
    matches = find_similar_titles(title, existing_titles, threshold=0.5, max_results=5)

    # Enrich matches with story identifiers
    title_to_story = {story.get("title"): story for story in backlog}
    enriched = []
    for match in matches:
        story = title_to_story.get(match["title"])
        if story:
            enriched.append(
                {
                    "identifier": story.get("identifier"),
                    "title": match["title"],
                    "similarity": match["similarity"],
                    "reason": match["reason"],
                    "state": story.get("state"),
                }
            )
    return enriched


async def create_story(
    title: str,
    description: str = "",
    priority: int | None = None,
    parent_id: str | None = None,
    acceptance_criteria: str = "",
    state: str | None = None,
    profile: str | None = None,
    labels: list[str] | None = None,
) -> dict:
    """Create a story from an approved suggestion; it carries one profile:<name> label."""
    # Check for duplicates before creating
    duplicates = await check_story_duplicates(title)
    if duplicates and duplicates[0]["similarity"] >= 0.9:
        # High-confidence duplicate — warn but proceed (caller can abort if needed)
        logger.warning(
            "potential duplicate detected: %r matches %s (%.2f similarity, %s)",
            title,
            duplicates[0]["identifier"],
            duplicates[0]["similarity"],
            duplicates[0]["reason"],
        )

    # Validate parent is an epic (not another story)
    # This is a best-effort check - if we can't validate, proceed anyway
    if parent_id:
        try:
            ancestor_epic = await find_ancestor_epic(parent_id)
            if ancestor_epic and ancestor_epic != parent_id:
                # Parent is not an epic; use the ancestor epic instead
                logger.info(
                    "create_story: parent %s is not an epic; using ancestor epic %s",
                    parent_id,
                    ancestor_epic,
                )
                parent_id = ancestor_epic
        except Exception as exc:
            # If validation fails (e.g., in tests without API key), proceed with original parent
            logger.debug("create_story: could not validate parent epic: %s", exc)

    profile, context = await _resolve_generation_profile(profile, title, description)
    choice = context.get("profile_choice") or {
        "profile": profile,
        "reason": "explicit profile requested",
        "source": "explicit",
    }
    # Merge the mandatory profile label with any caller-supplied category labels.
    story_labels = [profile_label(profile), *(labels or [])]
    if state:
        state = normalize_state(state)
        if state == REVIEW_STATE:
            raise UpstreamError("In Review cannot be used as an intake state")
        if state not in _ACTIVE_STATES:
            raise UpstreamError(f"unsupported intake state: {state}")
    if acceptance_criteria:
        description += "\n\n## Acceptance criteria\n" + acceptance_criteria
    refined = await review_and_refine_story(
        {"title": title, "description": description, "labels": story_labels}
    )
    description = refined.get("description") or description
    if state == READY_STATE:
        _check_ready(
            readiness_checklist(
                {
                    "title": title,
                    "description": description,
                    "priority": priority,
                    "parent": parent_id,
                    "state": state,
                },
                specs={"acceptance_criteria": acceptance_criteria},
            )
        )
    if parent_id:
        from grooming import claim_split_parent

        async with claim_split_parent(parent_id) as progress:
            if progress is None or (
                progress.get("split_plan") and not progress.get("split_done")
            ):
                raise UpstreamError(
                    f"split in progress for parent {parent_id}; retry later"
                )
            created = await create_issue(
                title, description, priority, parent_id, story_labels
            )
    else:
        created = await create_issue(
            title, description, priority, parent_id, story_labels
        )
    if acceptance_criteria.strip():
        await _try_write_spec_fields(
            created["identifier"], {"acceptance_criteria": acceptance_criteria.strip()}
        )
    await classify_story_on_create(created["identifier"], title, description)
    if state:
        await update_state(created["identifier"], state)
        created["state"] = state
    await _audit("story_create", created["identifier"], title)
    created["profile"] = profile
    created["profile_choice"] = choice
    return created


async def delete_story(identifier: str) -> dict:
    """Hard-delete a backlog story from Linear."""
    result = await delete_issue(identifier)
    await _audit("story_delete", identifier)
    return result


async def _auto_assign_story(identifier: str, assignee_email: str | None) -> None:
    try:
        story = await get_issue(identifier)
        if story.get("assignee"):
            return
        email = assignee_email or settings.story_default_assignee_email
        user = await find_user_by_email(email)
        if not user.get("id"):
            logger.warning(
                "no Linear user found for story %s assignee email %s", identifier, email
            )
            return
        await update_assignee(identifier, user["id"])
        logger.info("assigned story %s to %s", identifier, user.get("name") or email)
    except Exception as exc:  # noqa: BLE001 — assignment must not block story picking
        logger.warning("failed to auto-assign story %s: %s", identifier, exc)


async def pick_story(
    identifier: str,
    assignee_email: str | None = None,
    agent: str | None = None,
) -> dict:
    """Claim a backlog story into the Ready queue, recording the agent and pickup timestamp.

    Entering Ready does NOT stamp a start date — Linear's native startedAt is
    set only when the story is next moved to In Progress (actively worked).
    """
    story = await _ensure_editable(identifier)
    story = _prioritize_nearly_done_epics([story], [story])[0]
    if normalize_state(story.get("state")) == REVIEW_STATE:
        raise UpstreamError("story is In Review awaiting QA sign-off; cannot pick")
    await _require_ready(identifier, story)
    await update_state(identifier, READY_STATE)
    await _auto_assign_story(identifier, assignee_email)
    await _record_agent(identifier, "picked_by_agent", agent)
    await _audit("story_pick", identifier)
    try:
        await record_active_profile_usage("po_pick")
    except Exception as exc:  # noqa: BLE001  telemetry is best-effort
        logger.error("po: scope profile usage recording failed: %s", exc)
    return {"identifier": identifier, "state": READY_STATE}


def _has_acceptance_criteria(story: dict, specs: dict) -> bool:
    if has_real_acceptance_criteria(specs.get("acceptance_criteria")):
        return True
    sections = re.finditer(
        r"^[ \t]*##(?:[ \t]+\d+\.)?[ \t]+acceptance[ \t]+criteria[ \t]*\r?\n"
        r"(.*?)(?=^[ \t]*#{1,2}[ \t]|\Z)",
        story.get("description") or "",
        re.IGNORECASE | re.MULTILINE | re.DOTALL,
    )
    return any(has_real_acceptance_criteria(section[1]) for section in sections)


def _is_placeholder_only_acceptance_criteria(story: dict, specs: dict) -> bool:
    criteria = story_acceptance_criteria(story, specs)
    return is_placeholder_acceptance_criteria(
        criteria
    ) and not has_real_acceptance_criteria(criteria)


async def submit_qa_review(
    identifier: str,
    verdict: str,
    findings: str = "",
    evidence: list[str] | str | None = None,
    agent: str = QA_AGENT,
    *,
    submission_token: str | None = None,
    create_gap: bool = False,
    gap_category: str | None = None,
    gap_severity: str | None = None,
) -> dict:
    """Record an independent QA verdict and advance or return the story."""
    verdict = verdict.strip().lower()
    if verdict not in QA_VERDICTS:
        raise UpstreamError("verdict must be 'pass' or 'fail'")
    async with _get_review_lock(identifier):
        versioned = settings.issue_store == "mnemosyne"
        story = await get_issue(identifier)
        if not story.get("title"):
            raise UpstreamError(f"story {identifier} not found")
        item = await _load_story_specs_item(identifier) or {}
        mnemosyne_token = story.get("qa_submission_token") if versioned else None
        if versioned:
            if (
                not mnemosyne_token
                or _specs_submission_token(story, item) != submission_token
            ):
                raise UpstreamError(
                    "QA submission has changed or is missing; reload story specs"
                )
        # A submission token identifies a revision; it does not authenticate a Clio verdict.
        saved = story if versioned else item
        has_review = bool(saved.get("qa_verdict"))
        state = DONE_STATE if verdict == "pass" else IN_PROGRESS_STATE
        current_state = normalize_state(story.get("state"))
        if current_state != REVIEW_STATE and not (
            has_review and current_state == state
        ):
            raise UpstreamError("story must be In Review for QA review")
        if _is_placeholder_only_acceptance_criteria(story, item):
            raise UpstreamError(
                "story has placeholder-only acceptance criteria; "
                "replace them with real acceptance criteria before moving to Done"
            )
        reviewer = (agent or QA_AGENT).strip() or QA_AGENT
        if not has_review:
            if any(
                isinstance(assignee, str)
                and assignee.strip().casefold() == reviewer.casefold()
                for assignee in (story.get("assignee"), story.get("assignee_email"))
            ):
                raise UpstreamError(
                    "QA reviewer cannot be the story implementer/assignee"
                )
            if not _has_acceptance_criteria(story, item):
                raise UpstreamError("acceptance criteria are required for QA review")
        clean_findings = (findings or "").strip()
        if isinstance(evidence, str):
            evidence = evidence.replace("\n", ",")
        clean_evidence = _parse_blocked_by(evidence)
        if verdict == "pass" and not clean_evidence:
            raise UpstreamError("evidence is required for QA pass")
        if not all(is_http_url(link) for link in clean_evidence):
            raise UpstreamError("QA evidence must be absolute http(s) URLs")
        if verdict == "fail" and not clean_findings:
            raise UpstreamError("findings are required for QA fail")
        
        # COM-36: Verify API endpoints exist in OpenAPI spec
        if verdict == "pass":
            from api_endpoint_verifier import verify_story_endpoints
            story_code = story.get("description", "") + "\n" + story.get("acceptance_criteria", "")
            verification = await verify_story_endpoints(story_code)
            if not verification.get("verified") and verification.get("endpoints_checked", 0) > 0:
                mismatches = verification.get("mismatches", [])
                mismatch_details = "; ".join(
                    f"{m['method']} {m['path']}: {m['error']}" for m in mismatches
                )
                raise UpstreamError(
                    f"API endpoint verification failed: {mismatch_details}. "
                    "Ensure all endpoints referenced in story code exist in OpenAPI spec."
                )

        review_fields = {
            "qa_verdict": verdict,
            "qa_findings": clean_findings,
            "qa_evidence": clean_evidence,
            "qa_reviewer": reviewer,
        }
        if has_review and any(
            saved.get(key) != value for key, value in review_fields.items()
        ):
            raise UpstreamError(
                "a different QA review already exists for this submission"
            )
        if versioned:
            assert mnemosyne_token is not None
            result = await record_qa_review(
                identifier,
                verdict,
                clean_findings,
                clean_evidence,
                reviewer,
                submission_token=mnemosyne_token,
            )
            if result.get("state") != state or not result.get("reviewed_at"):
                raise UpstreamError("Mnemosyne returned an incomplete QA review")
            now = result["reviewed_at"]
            await _finalize_mnemosyne_review(
                identifier,
                item,
                {**review_fields, "qa_reviewed_at": now},
                mnemosyne_token,
            )
        elif not has_review:
            now = _now_iso()
            fields = {**review_fields, "qa_reviewed_at": now}
            if verdict == "pass" and not item.get("finished_by_agent"):
                fields.update(_qa_finish_fields(item, now))
            condition, values = _revision_condition(item, "qa_submission_token")
            revision, revision_values = _revision_condition(item, "specs_revision")
            try:
                await update_item_fields(
                    "po",
                    f"specs:{identifier}",
                    fields,
                    condition_expression=f"{condition} AND attribute_not_exists(qa_verdict) AND {revision}",
                    condition_attr_values={**values, **revision_values} or None,
                )
            except ClioConflictError as exc:
                raise UpstreamError(
                    "concurrent QA review already committed for this submission; reload story"
                ) from exc
        else:
            now = saved["qa_reviewed_at"]
        if not versioned:
            result = await record_qa_review(
                identifier, verdict, clean_findings, clean_evidence, reviewer
            )
            if (
                result.get("state") != state
                and normalize_state(story.get("state")) != state
            ):
                await update_state(identifier, state)
            detail = f"verdict={verdict}"
            if verdict == "pass":
                await _record_story_dates(
                    identifier, completed_at=now, start_if_missing=True
                )
            else:
                detail += f" findings={clean_findings[:300]}"
            await _audit(
                f"story_qa_{verdict}", identifier, detail=detail, timestamp=now
            )
    review = {
        "identifier": identifier,
        "state": state,
        "verdict": verdict,
        "findings": clean_findings,
        "evidence": clean_evidence,
        "reviewed_at": now,
        "reviewer": reviewer,
        "gap_created": False,
        "gap_identifier": None,
        "gap_suggestion": None,
    }
    await capture_qa_outcome(review, agent_id=QA_AGENT)
    if verdict == "pass":
        await post_ship_verification.capture_story_completion(identifier, story=story)
    
    # COM-27: Create QA gap if requested
    if create_gap and gap_category:
        try:
            from qa_gaps_issues import create_qa_gap
            from qa_gaps_issues import QAGapCreateRequest
            
            gap_request = QAGapCreateRequest(
                title=f"QA Gap: {gap_category} in {identifier}",
                description=f"Systemic gap identified during QA review of {identifier}.\n\nFindings: {clean_findings}",
                category=gap_category,
                severity=gap_severity or "medium",
                discovered_in_story=identifier,
            )
            gap_result = await create_qa_gap(gap_request)
            review["gap_created"] = True
            review["gap_identifier"] = gap_result.get("identifier")
        except Exception as exc:
            logger.warning("Failed to create QA gap during review: %s", exc)
            review["gap_suggestion"] = f"Gap creation failed: {exc}. Please create manually."
    
    return review


async def submit_epic_qa_review(
    identifier: str,
    verdict: str,
    findings: str = "",
    evidence: list[str] | str | None = None,
    agent: str = QA_AGENT,
) -> dict:
    """Record an epic-level QA verdict and advance the epic to Done if passed."""
    verdict = verdict.strip().lower()
    if verdict not in QA_VERDICTS:
        raise UpstreamError("verdict must be 'pass' or 'fail'")
    
    # Load the epic
    epic = await get_issue(identifier)
    if not epic.get("title"):
        raise UpstreamError(f"epic {identifier} not found")
    
    # Get all child stories
    all_issues = await list_issues(limit=1000)
    children = [i for i in all_issues if i.get("parent") == identifier]
    
    # Run epic QA checklist
    checklist = epic_qa_checklist(epic, children)
    
    if verdict == "pass" and not checklist.get("ready"):
        failed_checks = [item["label"] for item in checklist.get("items", []) if not item["passed"]]
        raise UpstreamError(
            f"Epic QA checklist not ready: {', '.join(failed_checks)}. "
            "Cannot pass epic QA until all checks pass."
        )
    
    # Parse evidence
    if isinstance(evidence, str):
        evidence = evidence.replace("\n", ",")
    clean_evidence = _parse_blocked_by(evidence)
    if verdict == "pass" and not clean_evidence:
        raise UpstreamError("evidence is required for epic QA pass")
    if not all(is_http_url(link) for link in clean_evidence):
        raise UpstreamError("QA evidence must be absolute http(s) URLs")
    
    clean_findings = (findings or "").strip()
    if verdict == "fail" and not clean_findings:
        raise UpstreamError("findings are required for epic QA fail")
    
    reviewer = (agent or QA_AGENT).strip() or QA_AGENT
    now = _now_iso()
    
    # Update epic fields
    fields = {
        "qa_verdict": verdict,
        "qa_findings": clean_findings,
        "qa_evidence": clean_evidence,
        "qa_reviewer": reviewer,
        "qa_reviewed_at": now,
    }
    
    if verdict == "pass":
        fields["state"] = DONE_STATE
        fields["completed_at"] = now
    else:
        fields["state"] = IN_PROGRESS_STATE
    
    # Update the epic in the issue store
    if settings.issue_store == "mnemosyne":
        from mnemosyne_client import update_issue_fields
        await update_issue_fields(identifier, fields)
    else:
        await update_item_fields("po", f"specs:{identifier}", fields)
    
    # Record audit
    detail = f"verdict={verdict}"
    if verdict == "pass":
        detail += f" evidence={clean_evidence}"
    else:
        detail += f" findings={clean_findings[:300]}"
    await _audit(f"epic_qa_{verdict}", identifier, detail=detail, timestamp=now)
    
    # Record QA outcome for the quality-analyst agent
    review = {
        "identifier": identifier,
        "state": fields["state"],
        "verdict": verdict,
        "findings": clean_findings,
        "evidence": clean_evidence,
        "reviewed_at": now,
        "reviewer": reviewer,
    }
    try:
        await capture_qa_outcome(review, agent_id=QA_AGENT)
    except Exception as exc:  # noqa: BLE001 — outcome capture fails soft
        logger.warning("Could not capture QA outcome for %s: %s", identifier, exc)
    
    return {
        "identifier": identifier,
        "state": fields["state"],
        "verdict": verdict,
        "findings": clean_findings,
        "evidence": clean_evidence,
        "reviewed_at": now,
        "reviewer": reviewer,
        "checklist_ready": checklist.get("ready", False),
    }


def _qa_finish_fields(item: dict, reviewed_at: str, agent: str | None = None) -> dict:
    if agent not in _AGENT_VALUES:
        agent = item.get("picked_by_agent")
    return {
        "finished_by_agent": agent if agent in _AGENT_VALUES else "homelab",
        "finished_at": reviewed_at,
    }


async def _finalize_mnemosyne_review(
    identifier: str, item: dict, review: dict, token: str, agent: str | None = None
) -> None:
    verdict = review["qa_verdict"]
    reviewed_at = review["qa_reviewed_at"]
    detail = f"verdict={verdict}"
    if verdict == "pass":
        fields = {"completed_at": reviewed_at}
        if not item.get("started_at"):
            fields["started_at"] = reviewed_at
        if not item.get("finished_by_agent"):
            fields.update(_qa_finish_fields(item, reviewed_at, agent))
    else:
        fields = {}
        findings = review.get("qa_findings") or ""
        detail += f" findings={findings[:300]}"
    condition, values = _revision_condition(item, "specs_revision")
    await update_item_fields(
        "po",
        f"specs:{identifier}",
        {**fields, **review, "qa_submission_token": token},
        remove_fields=["completed_at"] if verdict == "fail" else None,
        condition_expression=condition,
        condition_attr_values=values or None,
    )
    await _audit(
        f"story_qa_{verdict}",
        identifier,
        detail=detail,
        timestamp=reviewed_at,
        event_id=f"story-qa-{identifier}-{token}",
    )


async def complete_story(identifier: str, agent: str | None = None) -> dict:
    """Complete an approved story and record its completion and finish attribution."""
    async with _get_review_lock(identifier):
        if settings.issue_store == "mnemosyne":
            item = await _load_story_specs_item(identifier) or {}
            story = await get_issue(identifier)
            token = story.get("qa_submission_token")
            if (
                not token
                or story.get("qa_verdict") != "pass"
                or normalize_state(story.get("state")) != DONE_STATE
                or not story.get("qa_reviewed_at")
            ):
                raise UpstreamError(
                    "QA sign-off required for the current submission before Done"
                )
            await _finalize_mnemosyne_review(
                identifier,
                item,
                {field: story.get(field) for field in _QA_REVIEW_FIELDS},
                token,
                agent,
            )
            await _audit("story_complete", identifier)
            await post_ship_verification.capture_story_completion(
                identifier, story=story
            )
            return {"identifier": identifier, "state": DONE_STATE}
        story = await _ensure_editable(identifier)
        if normalize_state(story.get("state")) != REVIEW_STATE:
            raise UpstreamError("story must be In Review with QA sign-off before Done")
        item = await _load_story_specs_item(identifier) or {}
        if item.get("qa_verdict") != "pass":
            raise UpstreamError("QA sign-off required before Done")
        result = await record_qa_review(
            identifier,
            "pass",
            item.get("qa_findings") or "",
            item.get("qa_evidence") or [],
            item.get("qa_reviewer") or QA_AGENT,
        )
        if result.get("state") != DONE_STATE:
            await update_state(identifier, DONE_STATE)
        await _record_story_dates(
            identifier, completed_at=_now_iso(), start_if_missing=True
        )
        if not item.get("finished_by_agent"):
            await _record_agent(identifier, "finished_by_agent", agent)
        await _audit("story_complete", identifier)
        await post_ship_verification.capture_story_completion(identifier)
    return {"identifier": identifier, "state": DONE_STATE}


async def pick_main_story(
    identifier: str,
    assignee_email: str | None = None,
    agent: str | None = None,
) -> dict:
    """Pick a main story and its unfinished children under one feature branch."""
    items = await get_backlog()
    main_story = next(
        (item for item in items if item.get("identifier") == identifier), None
    )
    if main_story is None:
        raise UpstreamError(f"story {identifier} not found")
    if normalize_state(main_story.get("state")) == REVIEW_STATE:
        raise UpstreamError("story is In Review awaiting QA sign-off; cannot pick")

    def story_order(story: dict) -> tuple[int, str]:
        priority = story.get("priority")
        return (priority if isinstance(priority, int) else 99, story["identifier"])

    ordered_children = sorted(
        (
            item
            for item in items
            if item.get("parent") == identifier and item.get("identifier") != identifier
        ),
        key=story_order,
    )
    children = _prioritize_nearly_done_epics(ordered_children, items)
    # Keep terminal children in their original positions in the branch record.
    child_ids = [child["identifier"] for child in ordered_children]
    eligible = [
        main_story,
        *(
            child
            for child in children
            if normalize_state(child.get("state"))
            not in (_DONE_STATES | {REVIEW_STATE})
        ),
    ]
    children_by_parent, blocker_states = _readiness_links(items)
    specs_by_id = {
        spec["identifier"]: spec for spec in await list_story_specs(strict=True)
    }
    for story in eligible:
        story_id = story["identifier"]
        _check_ready(
            readiness_checklist(
                story,
                specs_by_id.get(story_id),
                children_by_parent.get(story_id.strip(), []),
                blocker_states,
            )
        )
    branch = f"feat/{identifier.lower()}"
    try:
        await put_item(
            "po",
            f"branch:{identifier}",
            identifier=identifier,
            branch=branch,
            sub_stories=child_ids,
            created_at=_now_iso(),
            updated_at=_now_iso(),
        )
    except Exception as exc:  # noqa: BLE001 — branch recording is best-effort
        logger.warning("failed to record branch for %s: %s", identifier, exc)

    for story in eligible:
        story_id = story["identifier"]
        await update_state(story_id, READY_STATE)
        await _auto_assign_story(story_id, assignee_email)
        await _record_agent(story_id, "picked_by_agent", agent)
        await _audit("main_story_pick", story_id)

    return {
        "identifier": identifier,
        "branch": branch,
        "children": child_ids,
        "state": READY_STATE,
    }


async def main_story_merge_ready(identifier: str) -> dict:
    """Report merge readiness once all children are in terminal states."""
    children = [
        item
        for item in await get_backlog()
        if item.get("parent") == identifier and item.get("identifier") != identifier
    ]
    pending = [
        child["identifier"]
        for child in children
        if child.get("state") not in _DONE_STATES
    ]
    return {
        "identifier": identifier,
        "ready": bool(children) and not pending,
        "total_children": len(children),
        "done_children": len(children) - len(pending),
        "pending": pending,
    }


async def epic_qa_checklist_result(identifier: str) -> dict:
    """Return the epic-level QA validation checklist for an epic."""
    backlog = await get_backlog()
    epic = next(
        (item for item in backlog if item.get("identifier") == identifier),
        None,
    )
    if epic is None:
        raise UpstreamError(f"epic {identifier} not found")
    children = [
        item
        for item in backlog
        if item.get("parent") == identifier and item.get("identifier") != identifier
    ]
    specs = await _load_story_specs_item(identifier) or {}
    return epic_qa_checklist(epic, children, specs=specs)


async def _definition_of_ready_checklist(identifier: str, story: dict) -> dict:
    backlog = await get_backlog()
    full_story = next(
        (item for item in backlog if item.get("identifier") == identifier), story
    )
    specs = await _load_story_specs_item(identifier) or {}
    children_by_parent, blocker_states = _readiness_links(backlog)
    return readiness_checklist(
        full_story,
        specs=specs,
        children=children_by_parent.get(identifier.strip(), []),
        blocker_states=blocker_states,
    )


async def _require_ready(identifier: str, story: dict) -> None:
    _check_ready(await _definition_of_ready_checklist(identifier, story))


def _check_ready(checklist: dict) -> None:
    unmet = [item for item in checklist["items"] if not item["passed"]]
    if unmet:
        raise NotReadyError(
            "story is not ready; unmet requirements: "
            + "; ".join(f"{item['label']} — {item['reason']}" for item in unmet)
        )


async def transition_story(identifier: str, state: str) -> dict:
    """Move a story to a non-terminal workflow state (Pending/Ready/Blocked/...)."""
    state = (state or "").strip()
    if state == DONE_STATE:
        try:
            story = await _ensure_editable(identifier)
            specs = await _load_story_specs_item(identifier) or {}
        except Exception as exc:
            raise UpstreamError("unsupported transition state: Done") from exc
        if _is_placeholder_only_acceptance_criteria(story, specs):
            raise UpstreamError(
                f"story {identifier} has placeholder-only acceptance criteria; "
                f"replace them with real acceptance criteria before moving to {state}"
            )
    if state not in _ACTIVE_STATES:
        raise UpstreamError(f"unsupported transition state: {state}")
    async with _get_review_lock(identifier):
        story = await _ensure_editable(identifier)
        if state == IN_PROGRESS_STATE and _is_placeholder_only_acceptance_criteria(
            story, await _load_story_specs_item(identifier) or {}
        ):
            raise UpstreamError(
                f"story {identifier} has placeholder-only acceptance criteria; "
                f"replace them with real acceptance criteria before moving to {state}"
            )
        if state == REVIEW_STATE:
            if normalize_state(story.get("state")) != IN_PROGRESS_STATE:
                raise UpstreamError(
                    "story must be In Progress before moving to In Review"
                )
            if not _has_acceptance_criteria(
                story, await _load_story_specs_item(identifier) or {}
            ):
                raise UpstreamError(
                    "acceptance criteria are required before moving to In Review"
                )
            fields = {"submitted_for_review_at": _now_iso()}
            remove_fields = [*_QA_REVIEW_FIELDS]
            if settings.issue_store == "mnemosyne":
                remove_fields.append("qa_submission_token")
            else:
                fields["qa_submission_token"] = uuid.uuid4().hex
            await update_item_fields(
                "po",
                f"specs:{identifier}",
                fields,
                remove_fields=remove_fields,
            )
        if state == READY_STATE:
            await _require_ready(identifier, story)
        await update_state(identifier, state)
        await _audit("story_transition", identifier, detail=f"state={state}")
    return {"identifier": identifier, "state": state}


async def migrate_legacy_states() -> dict:
    """Map legacy statuses to the closest new status without data loss.

    This is currently a no-op because the mapping is identity: the new states
    were additive and did not rename any legacy state.
    """
    migrated = []
    unchanged = 0
    unknown = []
    for story in await get_backlog():
        state = story.get("state") or ""
        new_state = LEGACY_STATE_MAP.get(state)
        if new_state is None:
            unknown.append({"identifier": story.get("identifier"), "state": state})
        elif new_state != state:
            await update_state(story.get("identifier"), new_state)
            migrated.append(
                {
                    "identifier": story.get("identifier"),
                    "from": state,
                    "to": new_state,
                }
            )
        else:
            unchanged += 1
    return {
        "mapping": LEGACY_STATE_MAP,
        "migrated": migrated,
        "unchanged": unchanged,
        "unknown": unknown,
    }


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


async def persist_lead_stage_transition(lead: dict, new_stage: str) -> dict:
    lead_id = str(lead.get("id") or lead.get("lead_id") or "").strip()
    if not lead_id:
        raise ValueError("lead id is required")
    app = str(lead.get("app") or LEAD_STAGE_APP)
    previous_stage = str(lead.get("stage") or lead.get("state") or "discovery")
    now = _now_iso()
    transition = {
        "state": new_stage,
        "at": now,
        "from": previous_stage,
        "to": new_stage,
        "from_stage": previous_stage,
        "to_stage": new_stage,
        "old_stage": previous_stage,
        "new_stage": new_stage,
        "previous_stage": previous_stage,
    }
    history = list(lead.get("history") or [])
    history.append(transition)
    updated = {key: value for key, value in lead.items() if key not in ("app", "id")}
    updated.update(stage=new_stage, state=new_stage, updated_at=now, history=history)
    result = await put_item(app, lead_id, **updated)
    try:
        # Clio replaces the whole item, so the history write must retain all lead fields.
        await put_item(app, lead_id, **updated)
    except Exception as exc:
        logger.warning(
            "failed to record stage transition history for lead %s: %s", lead_id, exc
        )
        history_recorded = False
    else:
        history_recorded = True
    logger.info("lead %s stage transition %s -> %s", lead_id, previous_stage, new_stage)
    return {**updated, "history_recorded": history_recorded, "put_result": result}


record_lead_stage_transition = persist_lead_stage_transition
update_lead_stage = persist_lead_stage_transition
persist_stage_transition = persist_lead_stage_transition


async def _record_story_dates(
    identifier: str,
    started_at: str | None = None,
    completed_at: str | None = None,
    clear_completed: bool = False,
    start_if_missing: bool = False,
) -> None:
    """Update only the story's date fields; a Clio failure is non-blocking."""
    try:
        fields = {}
        if started_at is not None:
            fields["started_at"] = started_at
        elif start_if_missing:
            existing = await _load_story_specs_item(identifier) or {}
            if not existing.get("started_at"):
                fields["started_at"] = _now_iso()
        if completed_at is not None and not clear_completed:
            fields["completed_at"] = completed_at
        if fields or clear_completed:
            await update_item_fields(
                "po",
                f"specs:{identifier}",
                fields,
                remove_fields=["completed_at"] if clear_completed else None,
            )
    except UpstreamError as exc:
        logger.warning("failed to record story dates for %s: %s", identifier, exc)


_ORDER_APP = "po"
_ORDER_ID = "story-order"


async def get_story_order() -> dict[str, int]:
    try:
        item = await get_item(_ORDER_APP, _ORDER_ID)
        ids = (item or {}).get("ids") or []
        if isinstance(ids, str):
            ids = json.loads(ids)
        if not isinstance(ids, list):
            return {}
        return {str(id_): idx for idx, id_ in enumerate(ids)}
    except Exception as exc:  # noqa: BLE001 — ordering must not block backlog reads
        logger.info("failed to read story order: %s", exc)
        return {}


async def attach_story_order(items: list[dict]) -> list[dict]:
    order = await get_story_order()
    for item in items:
        item["sort_order"] = order.get(item.get("identifier") or "")
    return sorted(
        items,
        key=lambda item: (
            (so := item.get("sort_order")) is None,
            so if so is not None else 0,
            item.get("priority") if isinstance(item.get("priority"), int) else 99,
            item.get("identifier") or "",
        ),
    )


async def reorder_story(identifier: str, before_identifier: str | None = None) -> dict:
    items = await get_backlog()
    ordered = await attach_story_order(items)
    ids = [it["identifier"] for it in ordered if it.get("identifier")]
    if identifier not in ids:
        raise UpstreamError(f"story {identifier} not found in backlog")
    ids.remove(identifier)
    if before_identifier is not None:
        if before_identifier not in ids:
            raise UpstreamError(
                f"target story {before_identifier} not found in backlog"
            )
        ids.insert(ids.index(before_identifier), identifier)
    else:
        ids.append(identifier)
    now = datetime.now(timezone.utc).isoformat()
    await put_item(_ORDER_APP, _ORDER_ID, ids=ids, updated_at=now)
    logger.info("reordered story %s before %s", identifier, before_identifier)
    return {"identifier": identifier, "sort_order": ids.index(identifier)}


async def set_priority(identifier: str, priority: int) -> dict:
    """Set a backlog story's priority (0=None, 1=Urgent, 2=High, 3=Medium, 4=Low)."""
    await _ensure_editable(identifier)
    result = await update_priority(identifier, priority)
    await _audit("story_priority", identifier, detail=f"priority={priority}")
    return result


def _parse_json_object(text: str) -> dict:
    """Parse an LLM JSON-object response, returning {} on any failure."""
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.strip("`").strip()
        if text.lower().startswith("json"):
            text = text[4:].strip()
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        return {}


async def create_story_from_input(
    input_text: str, profile: str | None = None, template_id: str | None = None
) -> dict:
    """Turn a free-form stakeholder input into a new story, via the LLM."""
    resolved_profile, profile_context = await _resolve_generation_profile(
        profile, input_text, load_focus=True
    )
    choice = profile_context.get("profile_choice") or {
        "profile": resolved_profile,
        "reason": "explicit profile requested",
        "source": "explicit",
    }
    labels = [profile_label(resolved_profile)]
    focus = (profile_context.get("focus") or "").strip()
    profile_line = (
        f"Target profile: {resolved_profile}."
        + (f" Focus for this profile: {focus}." if focus else "")
        + "\n\n"
    )
    template = await _load_story_template(template_id)
    template_text = await _story_template_text(template_id, template=template)
    template_line = (
        f"\n\nFollow this reusable story template when writing the description "
        f"(include each section that applies):\n\n{template_text}\n\n"
        if template_text
        else ""
    )
    prompt = (
        "You are a product owner for the Complete Automate platform (admin dashboard + "
        "microservices + homelab). A stakeholder gave this input:\n\n"
        f'"""{input_text}"""\n\n'
        f"{profile_line}"
        f"{template_line}"
        f"{_STORY_STRUCTURE_RULE}\n\n"
        f"{_PO_SCOPE_RULE}\n\n"
        "Turn it into a well-formed backlog story. Return ONLY a JSON object with "
        '"title" (short and imperative), "description" (2-4 sentences; include acceptance '
        'criteria required on a main story), and "priority" (1=Urgent, 2=High, 3=Medium, 4=Low).'
    )
    raw = await _generate_text_with_lessons(prompt)
    data = _parse_json_object(raw)

    title = (data.get("title") or input_text or "Untitled").strip()[:200]
    description = (data.get("description") or "").strip()
    priority = data.get("priority") if isinstance(data.get("priority"), int) else 3

    created = await create_issue(title, description, priority, labels=labels)
    await classify_story_on_create(created["identifier"], title, description)
    template_metadata = await _record_story_template_use(
        template_id, source="create_from_input", template=template
    )
    return {
        "identifier": created.get("identifier"),
        "url": created.get("url"),
        "title": title,
        "profile": resolved_profile,
        "profile_choice": choice,
        "description": description,
        "priority": priority,
        **template_metadata,
    }


async def record_decision(title: str, decision: str, description: str = "") -> None:
    """Append a product-owner decision to the wiki decisions log."""
    article_id = "product-decisions"
    try:
        existing = await get_article(article_id)
        content = existing.get("content") or ""
    except UpstreamError:
        content = ""

    now = datetime.now(timezone.utc).isoformat()
    line = f"- [{now}] **{decision.upper()}** — {title}"
    if description:
        line += f": {description}"
    new_content = (
        (content.rstrip() + "\n" + line)
        if content
        else f"# Product Owner Decisions\n\n{line}"
    )

    await put_wiki_article(
        article_id,
        "Product Owner Decisions",
        new_content,
        ["product-owner", "decisions"],
    )


async def decide(
    title: str,
    description: str = "",
    priority: int | None = None,
    decision: str = "approved",
    profile: str | None = None,
) -> dict:
    """Apply a decision: 'approved' also creates a Linear story; all are logged to the wiki."""
    decision = (decision or "postponed").lower()
    identifier = None
    resolved_profile = ""
    profile_choice = None
    if decision == "approved":
        resolved_profile, context = await _resolve_generation_profile(
            profile, title, description
        )
        profile_choice = context.get("profile_choice")
        labels = [profile_label(resolved_profile)]
        created = await create_issue(title, description, priority, labels=labels)
        identifier = created.get("identifier")
    await record_decision(title, decision, description)
    return {
        "decision": decision,
        "title": title,
        "identifier": identifier,
        "profile": resolved_profile,
        "profile_choice": profile_choice,
    }


async def decide_next(identifier: str, title: str, decision: str = "pick") -> dict:
    """Apply a next-story decision: 'pick' moves it to Ready; all are logged."""
    decision = (decision or "later").lower()
    label = f"{identifier} — {title}"
    if decision == "pick":
        try:
            story = await _ensure_editable(identifier)
            await _require_ready(identifier, story)
            await update_state(identifier, READY_STATE)
        except UpstreamError as exc:
            logger.warning("failed to move %s to Ready: %s", identifier, exc)
    await record_decision(label, decision, "next-story suggestion")
    return {"decision": decision, "title": label, "identifier": identifier}


async def digest() -> dict:
    """Aggregate next + improvements + drift into one digest."""
    next_r = await suggest_next()
    improv_r = await suggest_improvements()
    drift_r = await detect_drift()
    return {
        "next": next_r["recommendation"],
        "improvements": _format_improvements(improv_r["improvements"]),
        "drift": drift_r["findings"],
    }


def _gap_item(item: dict, detail: str | None = None) -> dict:
    return {
        "identifier": item.get("identifier"),
        "title": item.get("title"),
        "state": item.get("state"),
        "priority": item.get("priority"),
        "url": item.get("url"),
        "detail": detail,
    }


STALE_EPIC_DAYS = 30
_EPIC_LABELS = frozenset({"epic", "split-epic"})
_EPIC_ACTIVITY_FIELDS = (
    "updated_at",
    "updatedAt",
    "started_at",
    "completed_at",
    "picked_at",
    "finished_at",
    "created_at",
    "createdAt",
)


def _item_labels(item: dict) -> set[str]:
    labels = item.get("labels") or []
    if not isinstance(labels, list):
        return set()
    return {
        label.strip().lower()
        for label in labels
        if isinstance(label, str) and label.strip()
    }


def _is_epic(item: dict, parent_ids: set[str]) -> bool:
    identifier = item.get("identifier")
    if not isinstance(identifier, str) or not identifier:
        return False
    return identifier in parent_ids or bool(_item_labels(item) & _EPIC_LABELS)


async def find_ancestor_epic(identifier: str) -> str | None:
    """Walk up the parent chain to find the nearest ancestor epic.
    
    Returns the identifier of the ancestor epic, or None if no epic is found.
    An epic is identified by having the 'epic' or 'split-epic' label.
    """
    if not identifier:
        return None
    
    visited = set()
    current_id = identifier
    
    while current_id and current_id not in visited:
        visited.add(current_id)
        try:
            item = await get_issue(current_id)
            if not item:
                break
            
            # Check if this item is an epic
            labels = _item_labels(item)
            if labels & _EPIC_LABELS:
                return current_id
            
            # Move to parent
            parent = item.get("parent")
            if not parent or not isinstance(parent, str):
                break
            current_id = parent
        except Exception as exc:
            logger.warning("find_ancestor_epic: could not fetch %s: %s", current_id, exc)
            break
    
    return None


def _parse_epic_timestamp(value) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _story_latest_activity(item: dict) -> datetime | None:
    timestamps = [
        parsed
        for field in _EPIC_ACTIVITY_FIELDS
        if (parsed := _parse_epic_timestamp(item.get(field))) is not None
    ]
    return max(timestamps) if timestamps else None


async def build_coverage_gaps(
    *, now: datetime | None = None, stale_after_days: int = STALE_EPIC_DAYS
) -> dict:
    """Report epic coverage gaps and orphan stories with assignment targets."""
    backlog = await get_backlog()
    parent_ids = {
        item.get("parent")
        for item in backlog
        if isinstance(item, dict)
        and isinstance(item.get("parent"), str)
        and item.get("parent")
    }
    epic_ids = {
        item.get("identifier")
        for item in backlog
        if isinstance(item, dict)
        and isinstance(item.get("identifier"), str)
        and _is_epic(item, parent_ids)
    }
    children_by_parent: dict[str, list[dict]] = {}
    for item in backlog:
        if not isinstance(item, dict):
            continue
        parent = item.get("parent")
        if isinstance(parent, str) and parent:
            children_by_parent.setdefault(parent, []).append(item)

    reference = now or datetime.now(timezone.utc)
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=timezone.utc)
    cutoff = reference.astimezone(timezone.utc) - timedelta(days=stale_after_days)

    def sort_key(item: dict):
        priority = item.get("priority")
        return (
            priority if isinstance(priority, int) else 99,
            item.get("identifier") or "",
        )

    orphans: list[dict] = []
    empty_epics: list[dict] = []
    stale_epics: list[dict] = []
    epics_missing_ac: list[dict] = []

    for item in backlog:
        if not isinstance(item, dict):
            continue
        identifier = item.get("identifier")
        if not isinstance(identifier, str) or not identifier:
            continue
        state = item.get("state") or ""
        if identifier in epic_ids:
            if state in _DONE_STATES:
                continue
            active_children = [
                child
                for child in children_by_parent.get(identifier, [])
                if (child.get("state") or "") not in _DONE_STATES
            ]
            if not active_children:
                empty_epics.append(_gap_item(item, "no active stories"))
            else:
                description = (item.get("description") or "").lower()
                if "acceptance criteria" not in description:
                    epics_missing_ac.append(
                        _gap_item(item, "missing acceptance criteria")
                    )
                activity = [
                    timestamp
                    for child in active_children
                    if (timestamp := _story_latest_activity(child)) is not None
                ]
                if activity and max(activity) < cutoff:
                    last_activity = max(activity)
                    stale_epics.append(
                        _gap_item(
                            item,
                            "stale child stories (last activity "
                            f"{last_activity.date().isoformat()})",
                        )
                    )
        else:
            if state in _DONE_STATES:
                continue
            parent = item.get("parent")
            if not parent or parent not in epic_ids:
                orphans.append(_gap_item(item, "no epic"))

    orphans.sort(key=sort_key)
    empty_epics.sort(key=sort_key)
    stale_epics.sort(key=sort_key)
    epics_missing_ac.sort(key=sort_key)

    epic_options = [
        {
            "identifier": item["identifier"],
            "title": item.get("title") or "",
            "state": item.get("state"),
            "priority": item.get("priority"),
        }
        for item in backlog
        if isinstance(item, dict)
        and isinstance(item.get("identifier"), str)
        and item["identifier"] in epic_ids
        and not item.get("parent")
        and (item.get("state") or "") not in _DONE_STATES
    ]
    epic_options.sort(key=sort_key)

    summary = {
        "orphans": len(orphans),
        "empty_epics": len(empty_epics),
        "stale_epics": len(stale_epics),
        "epics_missing_ac": len(epics_missing_ac),
        "total": len(orphans)
        + len(empty_epics)
        + len(stale_epics)
        + len(epics_missing_ac),
    }
    return {
        "orphans": orphans,
        "empty_epics": empty_epics,
        "stale_epics": stale_epics,
        "epics_missing_ac": epics_missing_ac,
        "epics": epic_options,
        "summary": summary,
    }


async def assign_story_to_epic(identifier: str, epic_identifier: str) -> dict:
    """Assign an active story to a recognized active top-level epic."""
    story_id = str(identifier or "").strip()
    epic_id = str(epic_identifier or "").strip()
    if not story_id:
        raise ValueError("story identifier is required")
    if not epic_id:
        raise ValueError("epic identifier is required")
    if story_id == epic_id:
        raise ValueError("a story cannot be assigned to itself")

    backlog = await get_backlog()
    items = [item for item in backlog if isinstance(item, dict)]
    by_id = {
        item.get("identifier"): item
        for item in items
        if isinstance(item.get("identifier"), str) and item.get("identifier")
    }
    parent_ids = {
        item.get("parent")
        for item in items
        if isinstance(item.get("parent"), str) and item.get("parent")
    }
    epic_ids = {
        item.get("identifier")
        for item in items
        if isinstance(item.get("identifier"), str)
        and isinstance(item.get("identifier"), str)
        and _is_epic(item, parent_ids)
    }
    story = by_id.get(story_id)
    if story is None:
        raise ValueError(f"unknown story: {story_id}")
    target = by_id.get(epic_id)
    if target is None:
        raise ValueError(f"unknown epic: {epic_id}")
    if story_id in epic_ids:
        raise ValueError("epics cannot be assigned as child stories")
    if (story.get("state") or "") in _DONE_STATES:
        raise ValueError(f"story {story_id} is closed")
    if epic_id not in epic_ids:
        raise ValueError(f"target is not a recognized epic: {epic_id}")
    if target.get("parent"):
        raise ValueError("target epic must be top-level")
    if (target.get("state") or "") in _DONE_STATES:
        raise ValueError(f"epic {epic_id} is closed")
    current_parent = story.get("parent")
    if isinstance(current_parent, str) and current_parent in epic_ids:
        raise ValueError(f"story {story_id} already has an epic")

    await update_issue(story_id, parent_id=epic_id)
    await _audit("story_epic_assign", story_id, detail=f"epic={epic_id}")
    return {"identifier": story_id, "epic_identifier": epic_id}


async def bulk_update_priority(
    identifiers: list[str], priority: int, *, actor: str = "admin"
) -> dict:
    """Set priority on many backlog stories in one call.

    Each identifier is processed independently; a single failure does not abort
    the rest. Every successful update is recorded in the governance audit log
    with the same ``story_priority`` action as the single-story endpoint.
    """
    if not isinstance(identifiers, list) or not identifiers:
        raise ValueError("at least one story identifier is required")
    if (
        not isinstance(priority, int)
        or isinstance(priority, bool)
        or priority < 0
        or priority > 4
    ):
        raise ValueError("priority must be 0-4")
    seen: list[str] = []
    for raw in identifiers:
        text = str(raw or "").strip()
        if text and text not in seen:
            seen.append(text)
    if not seen:
        raise ValueError("at least one story identifier is required")
    updated: list[dict] = []
    failed: list[dict] = []
    for identifier in seen:
        try:
            await _ensure_editable(identifier)
            result = await update_priority(identifier, priority)
            await _audit(
                "story_priority",
                identifier,
                detail=f"priority={priority}",
            )
            updated.append(
                {
                    "identifier": identifier,
                    "priority": (
                        result.get("priority", priority)
                        if isinstance(result, dict)
                        else priority
                    ),
                }
            )
        except UpstreamError as exc:
            failed.append({"identifier": identifier, "error": str(exc)})
        except ValueError as exc:
            failed.append({"identifier": identifier, "error": str(exc)})
        except Exception as exc:  # noqa: BLE001 — best-effort per story
            failed.append({"identifier": identifier, "error": str(exc)})
    return {
        "updated": updated,
        "failed": failed,
        "priority": priority,
        "actor": actor,
    }


async def bulk_assign_epic(
    identifiers: list[str], epic_identifier: str, *, actor: str = "admin"
) -> dict:
    """Assign many backlog stories to the same epic in one call.

    Each identifier is processed independently; a single failure does not abort
    the rest. Every successful assignment is recorded in the governance audit
    log with the same ``story_epic_assign`` action as the single-story endpoint.
    """
    if not isinstance(identifiers, list) or not identifiers:
        raise ValueError("at least one story identifier is required")
    epic_id = str(epic_identifier or "").strip()
    if not epic_id:
        raise ValueError("epic identifier is required")
    seen: list[str] = []
    for raw in identifiers:
        text = str(raw or "").strip()
        if text and text not in seen:
            seen.append(text)
    if not seen:
        raise ValueError("at least one story identifier is required")
    updated: list[dict] = []
    failed: list[dict] = []
    for identifier in seen:
        try:
            await assign_story_to_epic(identifier, epic_id)
            await _audit(
                "story_epic_assign",
                identifier,
                detail=f"epic={epic_id}",
            )
            updated.append({"identifier": identifier, "epic_identifier": epic_id})
        except UpstreamError as exc:
            failed.append({"identifier": identifier, "error": str(exc)})
        except ValueError as exc:
            failed.append({"identifier": identifier, "error": str(exc)})
        except Exception as exc:  # noqa: BLE001 — best-effort per story
            failed.append({"identifier": identifier, "error": str(exc)})
    return {
        "updated": updated,
        "failed": failed,
        "epic_identifier": epic_id,
        "actor": actor,
    }


def _story_dict(item: dict) -> dict:
    return {
        "identifier": item.get("identifier"),
        "title": item.get("title"),
        "priority": item.get("priority"),
        "state": item.get("state"),
        "labels": item.get("labels") or [],
        "description": item.get("description"),
    }


def group_backlog(items: list[dict]) -> dict:
    """Group backlog items into epic headers, child identifiers, and orphans."""
    parent_ids = {item.get("parent") for item in items if item.get("parent")}
    epics: dict[str, dict] = {}
    for item in items:
        if item.get("identifier") in parent_ids:
            epics[item["identifier"]] = {
                "identifier": item["identifier"],
                "title": item["title"],
                "stories": [],
            }

    orphans: list[str] = []
    for item in items:
        identifier = item.get("identifier")
        if identifier in parent_ids:
            continue
        parent = item.get("parent")
        if parent and parent in epics:
            epics[parent]["stories"].append(identifier)
        else:
            orphans.append(identifier)

    for epic in epics.values():
        epic["stories"].sort()
    orphans.sort()
    return {
        "epics": sorted(epics.values(), key=lambda epic: epic["identifier"]),
        "orphans": orphans,
    }


def _started_main_story_ids(items: list[dict]) -> set[str]:
    """Return parent identifiers with a Ready, In Progress, or In Review child."""
    return {
        item["parent"]
        for item in items
        if isinstance(item, dict)
        and item.get("parent")
        and item["parent"] != item.get("identifier")
        and item.get("state") in {IN_PROGRESS_STATE, REVIEW_STATE, READY_STATE}
    }


def main_story_workstream(items: list[dict]) -> dict:
    """Group children by main story with completion and started signals."""

    def story_order(story: dict) -> tuple[int, str]:
        priority = story["priority"]
        return (priority if isinstance(priority, int) else 99, story["identifier"])

    started_ids = _started_main_story_ids(items)
    children_by_parent: dict[str, list[dict]] = {}
    standalone: list[dict] = []
    for item in items:
        identifier = item["identifier"]
        parent = item.get("parent")
        story = {
            "identifier": identifier,
            "title": item.get("title", ""),
            "state": item.get("state"),
            "priority": item.get("priority"),
            "labels": list(item.get("labels") or []),
        }
        if not parent:
            standalone.append(story)
        elif parent != identifier:
            children_by_parent.setdefault(parent, []).append(story)

    main_stories: list[dict] = []
    for item in items:
        identifier = item["identifier"]
        if identifier in children_by_parent:
            children = sorted(children_by_parent[identifier], key=story_order)
            main_stories.append(
                {
                    "identifier": identifier,
                    "title": item.get("title", ""),
                    "children": children,
                    "started": identifier in started_ids,
                    "total_children": len(children),
                    "done_children": sum(
                        child["state"] in _DONE_STATES for child in children
                    ),
                }
            )

    orphans = [
        story for story in standalone if story["identifier"] not in children_by_parent
    ]
    return {
        "main_stories": sorted(main_stories, key=lambda story: story["identifier"]),
        "orphans": sorted(orphans, key=story_order),
        "started_main_story_ids": sorted(started_ids),
    }


def _prioritize_started_main_children(
    active: list[dict], backlog: list[dict], *, started_ids: set[str] | None = None
) -> list[dict]:
    """Rank remaining children of a started main story ahead of other work.

    Outcome 4 of the main-story workstream: the PO finishes one main story
    end-to-end before moving to the next. A main story is "started" once any
    child is In Progress or Ready (see _started_main_story_ids); its remaining
    non-terminal children (the Ready candidates in ``active``) are ranked first
    so they are picked and finished before a different main story is started.
    The sort is stable, so within each group the existing ordering (UX-first,
    focus, priority) is preserved.
    """
    if started_ids is None:
        started_ids = _started_main_story_ids(backlog)
    if not started_ids:
        return active
    return sorted(
        active,
        key=lambda story: (
            0
            if story.get("parent") in started_ids
            and (story.get("state") or "") not in _DONE_STATES
            else 1
        ),
    )


def _prioritize_nearly_done_epics(
    active: list[dict], backlog: list[dict]
) -> list[dict]:
    """Keep started children first, then favor epics with less work left."""
    children_by_parent: dict[str, list[dict]] = {}
    for child in backlog:
        if not isinstance(child, dict):
            continue
        parent = str(child.get("parent") or "").strip()
        if parent and parent != child.get("identifier"):
            children_by_parent.setdefault(parent, []).append(child)

    epic_keys: dict[str, tuple[int, int, float]] = {}
    for parent, children in children_by_parent.items():
        states = [normalize_state(child.get("state")) for child in children]
        total = len(children)
        done_count = states.count(DONE_STATE)
        open_count = sum(state not in _DONE_STATES for state in states)
        completion_ratio = done_count / total if total else 0.0
        epic_keys[parent] = (open_count, -done_count, -completion_ratio)

    started_ids = _started_main_story_ids(backlog)

    def sort_key(story: dict) -> tuple[int, float, int, float]:
        parent = str(story.get("parent") or "").strip()
        started_rank = (
            0
            if parent
            and parent in started_ids
            and normalize_state(story.get("state")) not in _DONE_STATES
            else 1
        )
        return (started_rank, *epic_keys.get(parent, (float("inf"), 0, 0.0)))

    return sorted(active, key=sort_key)


async def build_roadmap() -> dict:
    """Build a structured roadmap: epics → stories, active stories sorted by priority."""
    backlog = await get_backlog()
    parent_ids = {item.get("parent") for item in backlog if item.get("parent")}
    epics: dict[str, dict] = {}
    for item in backlog:
        if item.get("identifier") in parent_ids:
            epics[item["identifier"]] = {
                "identifier": item["identifier"],
                "title": item["title"],
                "stories": [],
            }

    orphans: list[dict] = []
    for item in backlog:
        ident = item.get("identifier")
        if ident in parent_ids:
            continue  # it's an epic header
        story = _story_dict(item)
        parent = item.get("parent")
        if parent and parent in epics:
            epics[parent]["stories"].append(story)
        else:
            orphans.append(story)

    def sort_key(s: dict):
        pri = s.get("priority")
        return (pri if isinstance(pri, int) else 99, s.get("identifier") or "")

    for epic in epics.values():
        epic["stories"].sort(key=sort_key)
    orphans.sort(key=sort_key)

    ordered = sorted(epics.values(), key=lambda e: e["identifier"] or "")
    return {"epics": ordered, "orphans": orphans}


async def build_traceability() -> dict:
    """Build epic/story traceability with dependency links and shared dependencies."""
    backlog = await get_backlog()
    specs = {s["identifier"]: s for s in await list_story_specs()}

    parent_ids = {item.get("parent") for item in backlog if item.get("parent")}
    title_by_id = {
        item.get("identifier"): item.get("title")
        for item in backlog
        if item.get("identifier")
    }
    epic_by_story = {
        item.get("identifier"): item.get("parent")
        for item in backlog
        if item.get("identifier")
    }

    epics: dict[str, dict] = {}
    for item in backlog:
        if item.get("identifier") in parent_ids:
            epics[item["identifier"]] = {
                "identifier": item["identifier"],
                "title": item["title"],
                "stories": [],
            }

    orphans: list[dict] = []
    dependencies: list[dict] = []

    for item in backlog:
        identifier = item.get("identifier")
        if identifier in parent_ids:
            continue

        story_parent = item.get("parent")
        story = _story_dict(item)
        story = {
            key: story[key]
            for key in ("identifier", "title", "priority", "state", "labels")
        }
        story["dependencies"] = []

        for blocker_id in specs.get(identifier, {}).get("blocked_by", []):
            blocker_epic = epic_by_story.get(blocker_id)
            cross_epic = blocker_epic is not None and blocker_epic != story_parent
            story["dependencies"].append(
                {
                    "identifier": blocker_id,
                    "title": title_by_id.get(blocker_id),
                    "cross_epic": cross_epic,
                }
            )
            dependencies.append(
                {
                    "source": identifier,
                    "target": blocker_id,
                    "cross_epic": cross_epic,
                }
            )

        story["dependencies"].sort(key=lambda link: link["identifier"])

        if story_parent and story_parent in epics:
            epics[story_parent]["stories"].append(story)
        else:
            orphans.append(story)

    def sort_key(story: dict):
        priority = story.get("priority")
        return (
            priority if isinstance(priority, int) else 99,
            story.get("identifier") or "",
        )

    for epic in epics.values():
        epic["stories"].sort(key=sort_key)
    orphans.sort(key=sort_key)
    dependencies.sort(key=lambda edge: (edge["source"], edge["target"]))

    shared_dependencies = []
    try:
        article = await get_article("cross-epic-dependency-map")
        content = article.get("content", "")
        for line in content.splitlines():
            if not line.startswith("|"):
                continue

            cells = line.split("|")
            if len(cells) < 4:
                continue

            name_cell = cells[1].strip()
            consumers_cell = cells[2].strip()
            status = cells[3].strip().replace("**", "")
            consumer_ids = re.findall(r"COM-\d+", consumers_cell)

            if not name_cell or not consumer_ids:
                continue
            if re.fullmatch(r":?-+:?", name_cell):
                continue

            name_match = re.search(r"\*\*(.+?)\*\*", name_cell)
            if name_match:
                name = name_match.group(1).strip()
            else:
                name = name_cell.replace("*", "").strip()
                name = re.split(r"\s+for\s+|\s+—\s+", name, maxsplit=1)[0].strip()

            if not name:
                continue

            shared_dependencies.append(
                {
                    "name": name,
                    "consumers": [
                        {
                            "identifier": consumer_id,
                            "title": title_by_id.get(consumer_id),
                        }
                        for consumer_id in consumer_ids
                    ],
                    "status": status,
                }
            )
    except Exception as exc:  # noqa: BLE001 — dependency map is optional
        logger.warning("failed to fetch cross-epic dependency map: %s", exc)
        shared_dependencies = []

    return {
        "epics": sorted(epics.values(), key=lambda epic: epic["identifier"] or ""),
        "orphans": orphans,
        "dependencies": dependencies,
        "shared_dependencies": shared_dependencies,
    }


def _readiness_links(backlog: list[dict]) -> tuple[dict, dict]:
    children_by_parent: dict[str, list[dict]] = {}
    blocker_states = {}
    for item in backlog:
        identifier = item.get("identifier")
        blocker_states[identifier] = normalize_state(item.get("state"))
        parent = (item.get("parent") or "").strip()
        if parent and parent != (identifier or "").strip():
            children_by_parent.setdefault(parent, []).append(item)
    return children_by_parent, blocker_states


async def backlog_readiness() -> dict:
    """Build backlog-health readiness from template completeness and epic linkage."""
    backlog = await get_backlog()
    children_by_parent, blocker_states = _readiness_links(backlog)
    specs_by_id = {
        spec["identifier"]: spec for spec in await list_story_specs(strict=True)
    }
    stories: list[dict] = []

    for item in backlog:
        ident = item.get("identifier")
        if {"epic", "split-epic"}.intersection(item.get("labels") or []):
            continue
        state = blocker_states[ident]
        if state in _DONE_STATES:
            continue
        desc = item.get("description") or ""
        missing = [
            key
            for key, marker in _TEMPLATE_SECTIONS
            if marker.lower() not in desc.lower()
        ]
        parent = item.get("parent")
        parent_id = (parent or "").strip()
        story_id = (ident or "").strip()
        parent_state = blocker_states.get(parent_id)
        children = children_by_parent.get(story_id, [])
        linked = bool(children) or (
            bool(parent_id)
            and parent_id != story_id
            and parent_state not in _DONE_STATES
        )
        checklist = readiness_checklist(
            item,
            specs=specs_by_id.get(ident),
            children=children,
            blocker_states=blocker_states,
        )
        stories.append(
            {
                "identifier": ident or "",
                "title": item.get("title") or "",
                "state": state,
                "priority": item.get("priority"),
                "missing_sections": missing,
                "parent": parent,
                "epic_linked": linked,
                "ready": (not missing) and linked and checklist["ready"],
                "checklist": checklist["items"],
                "url": item.get("url"),
            }
        )

    stories.sort(
        key=lambda s: (
            not s["ready"],
            s["priority"] if isinstance(s["priority"], int) else 99,
            s["identifier"] or "",
        )
    )
    ready_count = sum(1 for s in stories if s["ready"])
    return {
        "stories": stories,
        "summary": {
            "total": len(stories),
            "ready": ready_count,
            "needs_work": len(stories) - ready_count,
        },
    }


async def story_structure_violations() -> dict:
    """Return backlog items and the items with story-structure violations."""
    backlog = await get_backlog()
    specs_by_id = {
        spec["identifier"]: spec for spec in await list_story_specs(strict=True)
    }
    children_by_parent: dict[str, list[dict]] = {}
    for item in backlog:
        identifier = str(item.get("identifier") or "").strip()
        parent = str(item.get("parent") or "").strip()
        if parent and parent != identifier:
            children_by_parent.setdefault(parent, []).append(item)

    missing_acceptance_criteria = []
    placeholder_acceptance_criteria = []
    blocked_placeholder_acceptance_criteria = []
    unparented = []
    for item in backlog:
        story = StoryStructure.model_validate(item)
        identifier = story.identifier.strip()
        children = structure_children(story, children_by_parent.get(identifier, []))
        criteria = story_acceptance_criteria(item, specs_by_id.get(identifier))
        result = validate_story_structure(
            story, sub_stories=children, acceptance_criteria=criteria
        )
        codes = {violation.code for violation in result.blocking_violations}
        if "missing_acceptance_criteria" in codes:
            missing_acceptance_criteria.append(item)
        if is_placeholder_acceptance_criteria(criteria):
            placeholder_acceptance_criteria.append(item)
        if "blocked_placeholder_acceptance_criteria" in codes:
            blocked_placeholder_acceptance_criteria.append(item)
        if "unparented_story" in codes:
            unparented.append(item)

    return {
        "total": len(backlog),
        "items": backlog,
        "missing_acceptance_criteria": missing_acceptance_criteria,
        "placeholder_acceptance_criteria": placeholder_acceptance_criteria,
        "blocked_placeholder_acceptance_criteria": blocked_placeholder_acceptance_criteria,
        "unparented": unparented,
    }


async def story_structure_compliance() -> dict:
    """Count story-structure violations across the entire backlog."""
    violations = await story_structure_violations()
    return {
        "total": violations["total"],
        "missing_acceptance_criteria": len(violations["missing_acceptance_criteria"]),
        "placeholder_acceptance_criteria": len(
            violations["placeholder_acceptance_criteria"]
        ),
        "blocked_placeholder_acceptance_criteria": len(
            violations["blocked_placeholder_acceptance_criteria"]
        ),
        "unparented": len(violations["unparented"]),
    }


def compute_burndown_rate(points: list[dict] | None) -> tuple[float, str]:
    """Compute finished/day rate over the last 7 points or the full window.

    Uses the last 7 points of the finished series and returns ``last_7_days``
    when at least 7 points exist; otherwise uses the full window and returns
    ``full_window``. Returns a zero rate when no points are finished, and
    tolerates None/non-dict points and non-numeric finished values.
    """
    series = [point for point in (points or []) if isinstance(point, dict)]
    if len(series) >= 7:
        window = series[-7:]
        basis = "last_7_days"
    else:
        window = series
        basis = "full_window"
    if not window:
        return 0.0, basis
    finished = 0.0
    for point in window:
        value = point.get("finished") or 0
        try:
            finished += float(value)
        except (TypeError, ValueError):
            continue
    if finished <= 0:
        return 0.0, basis
    return finished / len(window), basis


def _parse_burndown_date(
    value: str | date | None, field: str, today: date
) -> date | None:
    if value is None:
        return None
    invalid_format = f"invalid {field} date: expected ISO date YYYY-MM-DD"
    if isinstance(value, str):
        text = value.strip()
        try:
            value = date.fromisoformat(text)
        except ValueError as exc:
            raise ValueError(invalid_format) from exc
        if value.isoformat() != text:
            raise ValueError(invalid_format)
    if not isinstance(value, date) or isinstance(value, datetime):
        raise ValueError(invalid_format)
    if value > today:
        raise ValueError(f"invalid {field} date: cannot be in the future")
    return value


async def burn_down(
    start: str | date | None = None, end: str | date | None = None
) -> dict:
    """Compute the sprint burn-down from story start + completion dates.

    Scope = non-epic stories that are either active (not Done/Canceled/Archived/
    Duplicate) or Done with a recorded completion date. Each scope story has a
    start date (specs.started_at, else Linear created_at) and an optional
    completion date (specs.completed_at). By default the window starts at the
    earliest story start (at most 30 days back), or 14 days back if none parse.
    An explicit start can go back up to 90 days; older dates are clamped.
    The window always ends today, even if an earlier end is supplied.
    Each day reports the remaining count, linear ideal, and daily creation
    and completion counts.
    """
    today = None
    requested_start = None
    if start is not None or end is not None:
        today = date.today()
        requested_start = _parse_burndown_date(start, "start", today)
        _parse_burndown_date(end, "end", today)

    backlog = await get_backlog()
    specs = {spec["identifier"]: spec for spec in await list_story_specs()}
    parent_ids = {item.get("parent") for item in backlog if item.get("parent")}
    scope: list[dict] = []

    for item in backlog:
        identifier = item.get("identifier")
        if not identifier or identifier in parent_ids:
            continue
        spec = specs.get(identifier, {})
        completed_at = spec.get("completed_at")
        start_at = spec.get("started_at") or item.get("created_at")
        if item.get("state") in _DONE_STATES and not completed_at:
            continue
        scope.append(
            {
                "start": start_at,
                "created": item.get("created_at"),
                "completed": (
                    completed_at if item.get("state") in _DONE_STATES else None
                ),
            }
        )

    if not scope:
        return {
            "start": None,
            "end": None,
            "total": 0,
            "remaining": 0,
            "completed": 0,
            "points": [],
            "empty": True,
            "projected_days_to_finish": None,
            "projected_finish_date": None,
            "rate_basis": "full_window",
        }

    today = today or date.today()
    end = today

    def to_date(iso):
        if not iso:
            return None
        try:
            return datetime.fromisoformat(iso.replace("Z", "+00:00")).date()
        except (ValueError, TypeError):
            return None

    if requested_start is None:
        start_dates = [to_date(item["start"]) for item in scope]
        start_dates = [value for value in start_dates if value is not None]
        start = min(start_dates) if start_dates else today - timedelta(days=14)
        start = max(start, today - timedelta(days=30))
    else:
        start = max(requested_start, today - timedelta(days=90))

    total = len(scope)
    completed = sum(
        1
        for item in scope
        if (completed_at := to_date(item["completed"])) is not None
        and completed_at <= end
    )
    remaining = total - completed

    total_days = (end - start).days
    if requested_start is None and total_days == 0:
        total_days = 1  # Preserve the legacy two-point default for a same-day start.
    ideal_days = max(total_days, 1)
    points: list[dict] = []

    for i in range(total_days + 1):
        day = start + timedelta(days=i)
        done_by = sum(
            1
            for item in scope
            if (completed_at := to_date(item["completed"])) is not None
            and completed_at <= day
        )
        created_by = sum(1 for item in scope if to_date(item["created"]) == day)
        finished_by = sum(1 for item in scope if to_date(item["completed"]) == day)
        points.append(
            {
                "date": day.isoformat(),
                "remaining": total - done_by,
                "ideal": round(total * (1 - i / ideal_days), 2),
                "created": created_by,
                "finished": finished_by,
            }
        )

    rate, rate_basis = compute_burndown_rate(points)
    projected_days_to_finish = None
    projected_finish_date = None
    if rate > 0 and remaining > 0:
        projected_days_to_finish = math.ceil(remaining / rate)
        projected_finish_date = (
            end + timedelta(days=projected_days_to_finish)
        ).isoformat()

    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "total": total,
        "remaining": remaining,
        "completed": completed,
        "points": points,
        "empty": False,
        "projected_days_to_finish": projected_days_to_finish,
        "projected_finish_date": projected_finish_date,
        "rate_basis": rate_basis,
    }


def _render_roadmap_markdown(roadmap: dict) -> str:
    """Render a roadmap into markdown for the wiki article."""
    lines = ["# Product Roadmap", ""]
    for epic in roadmap["epics"]:
        lines.append(f"## {epic['title']} ({epic['identifier']})")
        for s in epic["stories"]:
            pri = _PRIORITY_LABELS.get(
                s["priority"] if isinstance(s["priority"], int) else -1, "?"
            )
            state = s.get("state") or "no state"
            lines.append(f"- [{pri}] {s['identifier']} — {s['title']} ({state})")
        if not epic["stories"]:
            lines.append("- (no stories)")
        lines.append("")
    if roadmap["orphans"]:
        lines.append("## Unparented")
        for s in roadmap["orphans"]:
            pri = _PRIORITY_LABELS.get(
                s["priority"] if isinstance(s["priority"], int) else -1, "?"
            )
            state = s.get("state") or "no state"
            lines.append(f"- [{pri}] {s['identifier']} — {s['title']} ({state})")
    return "\n".join(lines)


async def sync_roadmap() -> dict:
    """Build the roadmap and persist it to the product-roadmap wiki article."""
    roadmap = await build_roadmap()
    markdown = _render_roadmap_markdown(roadmap)
    await put_wiki_article(
        "product-roadmap", "Product Roadmap", markdown, ["product", "roadmap"]
    )
    return roadmap


def _focus_line(focus: str | None) -> str:
    return f" The current focus area is: {focus}." if focus else ""


async def get_active_profile_focus() -> dict:
    return await scope_profiles.get_active_profile_focus()


async def set_profile_focus(
    profile: str, focus: str, feature: str | None = None
) -> dict:
    return await scope_profiles.set_profile_focus(profile, focus, feature)


async def _active_profile_context_fail_soft() -> dict:
    try:
        return await get_active_profile_focus()
    except Exception as exc:
        logger.warning("po: failed to load active profile focus: %s", exc)
        return {
            "profile": None,
            "exists": False,
            "focus": None,
            "focus_feature": None,
            "in_scope": [],
            "out_of_scope": [],
        }


async def get_focus(
    user_id: str = "default", *, profile_context: dict | None = None
) -> str | None:
    """Return profile focus, then global focus, then the legacy per-user value."""
    if profile_context is None:
        profile_context = await _active_profile_context_fail_soft()
    focus = profile_context.get("focus")
    if isinstance(focus, str) and focus.strip():
        return focus.strip()
    active = await get_active_focus_area()
    if active:
        return active
    item = await get_item("po", f"focus:{user_id}")
    return (item or {}).get("focus")


async def set_focus(user_id: str, focus: str) -> dict:
    """Persist a user's PO focus area and sync it as the active focus area."""
    await put_item("po", f"focus:{user_id}", focus=focus)
    try:
        await set_active_focus_area(focus)
    except (ValueError, UpstreamError) as exc:
        logger.warning("failed to sync focus area to store: %s", exc)
    return {"focus": focus}


def _qa_spec_fields(item: dict) -> dict:
    return {
        "qa_verdict": item.get("qa_verdict"),
        "qa_findings": item.get("qa_findings", ""),
        "qa_evidence": _parse_blocked_by(item.get("qa_evidence")),
        "qa_reviewed_at": item.get("qa_reviewed_at"),
        "qa_reviewer": item.get("qa_reviewer"),
        "submitted_for_review_at": item.get("submitted_for_review_at"),
    }


def _story_specs(identifier: str, item: dict) -> dict:
    return {
        "identifier": identifier,
        "acceptance_criteria": item.get("acceptance_criteria", ""),
        "test_notes": item.get("test_notes", ""),
        "copilot_prompt": item.get("copilot_prompt", ""),
        "blocked_by": _parse_blocked_by(item.get("blocked_by")),
        "rollback_steps": _parse_blocked_by(item.get("rollback_steps")),
        "test_evidence": _parse_blocked_by(item.get("test_evidence")),
        "failure_handling": item.get("failure_handling", ""),
        "blocked_questions": list(item.get("blocked_questions") or []),
        "started_at": item.get("started_at"),
        "completed_at": item.get("completed_at"),
        **{field: item[field] for field in _ATTRIBUTION_FIELDS if field in item},
        **_qa_spec_fields(item),
    }


async def _load_story_specs_item(identifier: str) -> dict | None:
    return await get_item_strict("po", f"specs:{identifier}")


def _revision_condition(item: dict, field: str) -> tuple[str, dict]:
    if field not in item:
        return f"attribute_not_exists({field})", {}
    return f"{field} = :{field}", {f":{field}": item[field]}


def _overlay_mnemosyne_qa(specs: dict, story: dict) -> None:
    specs.update({field: story.get(field) for field in _QA_REVIEW_FIELDS})
    specs["qa_findings"] = story.get("qa_findings") or ""
    specs["qa_evidence"] = story.get("qa_evidence") or []
    specs["completed_at"] = story.get("completed_at")


def _specs_submission_token(story: dict, item: dict) -> str | None:
    token = story.get("qa_submission_token")
    revision = item.get("specs_revision")
    # Bind the reviewer's snapshot to Clio's criteria as well as Mnemosyne's submission.
    return f"{token}:{revision}" if token and revision else token


async def get_story_specs(identifier: str) -> dict:
    """Return a story's specs and QA review."""
    item = await _load_story_specs_item(identifier) or {}
    specs = _story_specs(identifier, item)
    if settings.issue_store == "mnemosyne":
        story = await get_issue(identifier)
        _overlay_mnemosyne_qa(specs, story)
        specs["qa_submission_token"] = _specs_submission_token(story, item)
        specs["qa_story_description"] = story.get("description")
    return specs


async def set_story_specs(
    identifier: str,
    acceptance_criteria: str = "",
    test_notes: str = "",
    copilot_prompt: str = "",
    blocked_by: list[str] | None = None,
    rollback_steps: list[str] | None = None,
    failure_handling: str = "",
    test_evidence: list[str] | None = None,
    blocked_questions: list[dict] | None = None,
) -> dict:
    """Persist a story's acceptance criteria + test notes + Copilot prompt to Clio KV."""
    fields = {
        "acceptance_criteria": acceptance_criteria,
        "test_notes": test_notes,
        "copilot_prompt": copilot_prompt,
        "blocked_by": blocked_by or [],
        "rollback_steps": _parse_blocked_by(rollback_steps),
        "failure_handling": failure_handling,
        "test_evidence": _parse_blocked_by(test_evidence),
    }
    if blocked_questions is not None:
        fields["blocked_questions"] = blocked_questions
    async with _get_review_lock(identifier):
        if settings.issue_store == "mnemosyne":
            return await _publish_mnemosyne_specs(identifier, fields)
        item = await update_item_fields(
            "po",
            f"specs:{identifier}",
            {**fields, "specs_revision": uuid.uuid4().hex},
            remove_fields=[*_QA_REVIEW_FIELDS, "qa_submission_token"],
        )
        return _story_specs(identifier, item)


async def _publish_mnemosyne_specs(identifier: str, fields: dict) -> dict:
    original = await _load_story_specs_item(identifier) or {}
    story = await get_issue(identifier)
    revision = original.get("specs_revision")
    published = story.get("qa_specs_revision")
    specs = _story_specs(identifier, original)
    if all(specs.get(key) == value for key, value in fields.items()):
        if revision and published == f"pending:{revision}":
            await mnemosyne_client.update_issue(
                identifier,
                qa_specs_revision=revision,
                expected_qa_specs_revision=published,
            )
        elif published not in (None, revision):
            raise UpstreamError(
                "story specs publication in progress; retry the same edit"
            )
        _overlay_mnemosyne_qa(specs, story)
        specs["qa_submission_token"] = _specs_submission_token(story, original)
        return specs

    # An identical retry can finish an interrupted publication, but cannot overwrite a newer edit.
    next_revision = uuid.uuid5(
        uuid.NAMESPACE_OID, json.dumps([revision, fields], sort_keys=True)
    ).hex
    pending = f"pending:{next_revision}"
    if published not in (None, revision, pending):
        raise UpstreamError("story specs publication in progress; retry the same edit")
    await mnemosyne_client.update_issue(
        identifier, qa_specs_revision=pending, expected_qa_specs_revision=published
    )
    condition, values = _revision_condition(original, "specs_revision")
    item = await update_item_fields(
        "po",
        f"specs:{identifier}",
        {**fields, "specs_revision": next_revision},
        remove_fields=[*_QA_REVIEW_FIELDS, "qa_submission_token"],
        condition_expression=condition,
        condition_attr_values=values or None,
    )
    await mnemosyne_client.update_issue(
        identifier, qa_specs_revision=next_revision, expected_qa_specs_revision=pending
    )
    return _story_specs(identifier, item)


def _parse_blocked_by(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return []


async def list_story_specs(*, strict: bool = False) -> list[dict]:
    kwargs = {"strict": True} if strict else {}
    items = await query_items("po", id_prefix="specs:", **kwargs)
    specs = []
    for item in items:
        item_id = item.get("id", "")
        if not item_id.startswith("specs:"):
            continue
        specs.append(_story_specs(item_id[len("specs:") :], item))
    if specs and settings.issue_store == "mnemosyne":
        stories = {
            story["identifier"]: story
            for story in await mnemosyne_client.get_backlog(strict=True)
        }
        for spec in specs:
            _overlay_mnemosyne_qa(spec, stories.get(spec["identifier"], {}))
    return specs


async def suggest_focus() -> dict:
    """Propose the next focus area (app/feature) from the backlog, with reasoning."""
    backlog = await get_backlog()
    active = _active_stories(backlog)
    prompt = (
        "You are a product owner for the Complete Automate platform (admin dashboard + "
        "microservices + homelab). Here is the current backlog:\n\n"
        f"{_backlog_text(active[:20])}\n\n"
        "Analyze the backlog and propose the SINGLE most valuable app or feature to focus "
        "on next. Consider highest-priority stories, clusters of related stories, and "
        'business value. Return ONLY a JSON object with "focus" (a short label like '
        '"Backup hardening" or "Admin PWA") and "reasoning" (2-3 sentences). '
        f"{_PO_SCOPE_RULE}"
    )
    raw = await _generate_text_with_lessons(prompt)
    data = _parse_json_object(raw)
    return {
        "focus": (data.get("focus") or "").strip(),
        "reasoning": (data.get("reasoning") or "").strip(),
    }


async def propose_focus(user_id: str = "default") -> dict:
    """Propose and record a focus for the active scope profile only."""
    context = await _active_profile_context_fail_soft()
    profile = context.get("profile")
    result = {
        "profile": profile,
        "focus": "",
        "reasoning": "",
        "feature": None,
        "recorded": False,
    }
    if not profile or not context.get("exists"):
        return {**result, "error": "no active scope profile"}

    active = _filter_for_active_profile(_active_stories(await get_backlog()), profile)
    current_focus = context.get("focus") or await get_focus(
        user_id, profile_context=context
    )
    prompt = (
        "You are a product owner proposing focus for one Oracle scope profile.\n"
        f"Profile: {context.get('label') or profile} ({profile})\n"
        f"Scope: {context.get('scope_text', '')}\n"
        f"In scope: {json.dumps(context.get('in_scope', []))}\n"
        f"Out of scope: {json.dumps(context.get('out_of_scope', []))}\n"
        f"Current focus: {current_focus or '(none)'}\n\n"
        f"Active backlog:\n{_backlog_text(active[:20])}\n\n"
        "Propose a SINGLE focus for this profile aligned with its scope. "
        'Return ONLY a JSON object with "focus" (a short label) and '
        '"reasoning" (2-3 sentences). '
        f"{_PO_SCOPE_RULE}"
    )
    data = _parse_json_object(await _generate_text_with_lessons(prompt))
    for field in ("focus", "reasoning"):
        value = data.get(field)
        if isinstance(value, str):
            result[field] = value.strip()
    focus = result["focus"]
    if not focus:
        logger.warning("po: no focus proposed for scope profile %s", profile)
        return result

    feature = await _focus_feature_fail_soft(focus)
    result["feature"] = feature
    try:
        await set_profile_focus(profile, focus, feature)
    except Exception as exc:
        logger.warning(
            "po: failed to record focus for scope profile %s: %s", profile, exc
        )
    else:
        result["recorded"] = True
    return result
