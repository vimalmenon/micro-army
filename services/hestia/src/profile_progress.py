"""Live, profile-scoped progress from board and audit snapshots."""

import asyncio
import hashlib
import json
import logging
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from functools import partial

from pydantic import TypeAdapter

from clio_client import query_items
from feature_classifier import (
    CANONICAL_FEATURES,
    FEATURE_ALIASES,
    FEATURE_KEYS,
    list_story_features,
    match_feature,
)
from issue_client import get_backlog
from scope_timeline import build_profile_timeline
from sophia_models import ProfileProgressScopeChange
from story_states import IN_FLIGHT_STATES, STORY_STATES, normalize_state
from title_prefix import parse_profile_tag

logger = logging.getLogger(__name__)
CACHE_TTL_SECONDS = 60
UNCLASSIFIED = "unclassified"
_FEATURE_NAMES = {
    **{name.casefold(): name for name in CANONICAL_FEATURES},
    **{slug: str(entry["name"]) for slug, entry in FEATURE_KEYS.items()},
    **FEATURE_ALIASES,
    UNCLASSIFIED: UNCLASSIFIED,
}
_SCOPE_CHANGES = TypeAdapter(list[ProfileProgressScopeChange])
_ISSUE_ID = re.compile(r"\b[A-Z][A-Z0-9]*-\d+\b", re.IGNORECASE)


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _labels(item: dict) -> list[str]:
    labels = item.get("labels")
    return (
        [_text(label).strip().casefold() for label in labels]
        if isinstance(labels, list)
        else []
    )


def _profile_label(item: dict) -> str | None:
    return next(
        (
            label[8:]
            for label in _labels(item)
            if label.startswith("profile:") and label[8:]
        ),
        None,
    )


def _issue(item: dict) -> dict:
    priority = item.get("priority")
    return {
        "identifier": item["identifier"],
        "title": _text(item.get("title")),
        "state": normalize_state(item.get("state")) or "Unknown",
        "priority": priority if type(priority) is int else None,
        "url": _text(item.get("url")) or None,
    }


def _reasons(value: object) -> list[str]:
    if isinstance(value, str):
        value = value.split(",")
    if not isinstance(value, list):
        return []
    reasons = []
    for part in value:
        text = _text(part).strip()
        if text:
            reasons.append(text)
    return reasons


def _counts(stories: list[dict]) -> tuple[dict, dict[str, int]]:
    counts = Counter(story["state"] for story in stories)
    states = dict.fromkeys(STORY_STATES, 0)
    states.update(sorted(counts.items()))
    return {
        "total": len(stories),
        "shipped": states["Done"],
        "in_flight": sum(states[state] for state in IN_FLIGHT_STATES),
        "blocked": states["Blocked"],
        "coverage_pct": (
            round(100 * states["Done"] / len(stories), 2) if stories else 0.0
        ),
    }, states


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _story_feature(item: dict, story: dict, feature_map: dict[str, str]) -> str:
    mapped = _text(feature_map.get(story["identifier"])).strip().casefold()
    if mapped:
        return _FEATURE_NAMES.get(mapped, mapped)
    inline = _text(item.get("feature")).strip().casefold()
    if inline:
        return _FEATURE_NAMES.get(inline, inline)
    return (
        match_feature(story["title"] + "\n" + _text(item.get("description")))
        or UNCLASSIFIED
    )


def compute_profile_progress(
    profile: str,
    backlog: list[dict],
    *,
    specs: dict[str, dict] | None = None,
    feature_map: dict[str, str] | None = None,
    feature: str | None = None,
    scope_changes: list[dict] | None = None,
) -> dict:
    """Compute deterministic profile progress from supplied board/spec snapshots."""
    profile = profile.strip().casefold()
    requested = feature.strip().casefold() if feature is not None else None
    selected = (
        _FEATURE_NAMES.get(requested, requested) if requested is not None else None
    )
    specs, feature_map = specs or {}, feature_map or {}
    board = {
        item["identifier"]: item
        for item in backlog
        if isinstance(item, dict) and _text(item.get("identifier"))
    }
    parents = {_text(item.get("parent")) for item in board.values()}
    epics = {
        key: item
        for key, item in board.items()
        if key in parents or {"epic", "split-epic"}.intersection(_labels(item))
    }
    board_index = {key.casefold(): key for key in board}
    stories = []
    for key, item in board.items():
        if key in epics:
            continue
        story = _issue(item)
        parent = _text(item.get("parent")) or None
        owner = _profile_label(item) or parse_profile_tag(story["title"])
        if owner is None:
            owner = _profile_label(epics.get(parent or "", {}))
        if owner != profile:
            continue
        area = _story_feature(item, story, feature_map)
        if selected is not None and area != selected:
            continue
        story.update(parent=parent, feature=area, blocked_by=[], blocker_states={})
        if story["state"] == "Blocked":
            inline = item.get("specs")
            stored = specs.get(key)
            reasons = list(
                dict.fromkeys(
                    _reasons(
                        stored.get("blocked_by") if isinstance(stored, dict) else None
                    )
                    + _reasons(item.get("blocked_by"))
                    + _reasons(
                        inline.get("blocked_by") if isinstance(inline, dict) else None
                    )
                )
            )
            blocker_ids = sorted(
                {
                    match.casefold()
                    for reason in reasons
                    for match in _ISSUE_ID.findall(reason)
                }
            )
            story.update(
                blocked_by=reasons,
                blocker_states={
                    board_index[match]: normalize_state(
                        board[board_index[match]].get("state")
                    )
                    or "Unknown"
                    for match in blocker_ids
                    if match in board_index
                },
            )
        stories.append(story)
    stories.sort(
        key=lambda story: (
            story["priority"] is None,
            story["priority"] if story["priority"] is not None else 0,
            story["identifier"],
        )
    )

    by_epic, by_feature = defaultdict(list), defaultdict(list)
    for story in stories:
        by_epic[story["parent"]].append(story)
        by_feature[story["feature"]].append(story)
    if selected is not None:
        by_feature.setdefault(selected, [])
    epic_rows = []
    for key, item in sorted(epics.items()):
        children = by_epic[key]
        owner = _profile_label(item) or parse_profile_tag(_text(item.get("title")))
        if not children and (selected is not None or owner != profile):
            continue
        counts, states = _counts(children)
        total = counts.pop("total")
        epic_rows.append(
            dict(
                _issue(item),
                **counts,
                total_stories=total,
                states=states,
                story_ids=[story["identifier"] for story in children],
            )
        )
    feature_rows = []
    for area, children in sorted(by_feature.items()):
        counts, states = _counts(children)
        feature_rows.append(
            dict(feature=area, **counts, states=states, stories=children)
        )
    summary, states = _counts(stories)
    data = {
        "profile": profile,
        "feature": selected,
        "total_stories": summary["total"],
        "shipped_count": summary["shipped"],
        "in_flight_count": summary["in_flight"],
        "blocked_count": summary["blocked"],
        "summary": summary,
        "states": states,
        "shipped": [story for story in stories if story["state"] == "Done"],
        "in_flight": [story for story in stories if story["state"] in IN_FLIGHT_STATES],
        "blocked": [story for story in stories if story["state"] == "Blocked"],
        "epics": epic_rows,
        "features": feature_rows,
        "scope_changes": sorted(
            scope_changes or [],
            key=lambda event: (_text(event.get("timestamp")), _text(event.get("id"))),
            reverse=True,
        ),
    }
    return dict(data, fingerprint=_digest(data))


async def _read_specs() -> dict[str, dict]:
    rows = await query_items("po", id_prefix="specs:", strict=True)
    specs = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        row_id = _text(row.get("id"))
        if row_id.startswith("specs:"):
            specs[row_id.removeprefix("specs:")] = row
    return specs


async def _read_scope_changes(profile: str, limit: int) -> list[dict]:
    return (await build_profile_timeline(profile, limit=limit))["items"]


async def build_profile_progress(
    profile: str,
    *,
    feature: str | None = None,
    scope_change_limit: int = 10,
    now: datetime | None = None,
    backlog: list[dict] | None = None,
    specs: dict[str, dict] | None = None,
    feature_map: dict[str, str] | None = None,
    scope_changes: list[dict] | None = None,
) -> dict:
    """Read live board/audit sources independently (fail-soft per section)."""

    async def load(section, supplied, fetch, default):
        try:
            value = await fetch() if supplied is None else supplied
            if not isinstance(value, type(default)):
                raise ValueError("unexpected payload type")
            if section == "board" and not all(isinstance(row, dict) for row in value):
                raise ValueError("board rows must be objects")
            if section == "scope_changes":
                value = _SCOPE_CHANGES.dump_python(
                    _SCOPE_CHANGES.validate_python(value), mode="json"
                )
            return value, True
        except Exception:
            logger.warning(
                "profile progress %s read failed for %s",
                section,
                profile,
                exc_info=True,
            )
            return default, False

    reads = {
        "board": load("board", backlog, get_backlog, []),
        "specs": load("specs", specs, _read_specs, {}),
        "features": load("features", feature_map, list_story_features, {}),
        "scope_changes": load(
            "scope_changes",
            scope_changes,
            partial(
                _read_scope_changes,
                profile.strip().casefold(),
                scope_change_limit,
            ),
            [],
        ),
    }
    results = dict(zip(reads, await asyncio.gather(*reads.values()), strict=True))
    sections = {name: healthy for name, (_, healthy) in results.items()}
    warnings = [
        f"{name} unavailable" for name, healthy in sections.items() if not healthy
    ]
    data = compute_profile_progress(
        profile,
        results["board"][0],
        specs=results["specs"][0],
        feature_map=results["features"][0],
        feature=feature,
        scope_changes=results["scope_changes"][0],
    )
    data["scope_changes"] = data["scope_changes"][:scope_change_limit]
    data.pop("fingerprint")
    data.update(sections=sections, partial=bool(warnings), warnings=warnings)
    return dict(
        data,
        fingerprint=_digest(data),
        computed_at=(now or datetime.now(timezone.utc)).isoformat(),
        cache_ttl_seconds=CACHE_TTL_SECONDS,
    )
