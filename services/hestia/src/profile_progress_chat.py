"""Deterministic profile progress answers and recorded board snapshots."""

import asyncio
import logging
import re
from datetime import datetime, timedelta, timezone

import clio_client
import feature_classifier
import issue_client
import scope_profiles
from profile_progress import (
    _digest,
    _issue,
    _labels,
    _profile_label,
    _reasons,
    _story_feature,
    _text,
)
from story_states import ACTIVE_STATES, normalize_state
from title_prefix import parse_profile_tag

logger = logging.getLogger(__name__)
FEED_APP = "profile-progress-feed"
_PR_URL = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/pull/\d+\b")


class UnknownProfileError(ValueError):
    def __init__(self, profile: str):
        super().__init__(f"unknown profile '{profile}'")


async def _resolve_profile(profile: str, *, profile_doc: dict | None = None) -> dict:
    profile = profile.strip().casefold()
    if profile_doc is None:
        profile_doc = await _read(scope_profiles.get_profile, profile)
    if profile_doc is not None:
        return profile_doc
    if profile not in scope_profiles.ALLOCATION_NAMES:
        raise UnknownProfileError(profile)
    return {"name": profile, "in_scope": [], "out_of_scope": [], "business_intent": ""}


def _utc(now: datetime) -> datetime:
    return (
        now.astimezone(timezone.utc) if now.tzinfo else now.replace(tzinfo=timezone.utc)
    )


def _timestamp(value: object) -> datetime | None:
    text = _text(value)
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return _utc(datetime.fromisoformat(text))
    except (ValueError, OverflowError):
        return None


def is_rollup_stale(rollup: dict, now: datetime | None = None) -> bool:
    computed_at = _timestamp(rollup.get("computed_at"))
    ttl = rollup.get("stale_after_minutes", 15)
    if computed_at is None or type(ttl) is not int or ttl < 0:
        return True
    return (_utc(now or datetime.now(timezone.utc)) - computed_at) / timedelta(
        minutes=1
    ) > ttl


def _profile_features(profile_doc: dict, rollup: dict) -> list[dict]:
    names = {
        feature_classifier.match_feature(entry)
        for key in ("in_scope", "out_of_scope")
        for entry in profile_doc.get(key) or []
        if isinstance(entry, str)
        and not entry.strip().casefold().startswith(("route:", "param:", "focus:"))
    }
    rows = [
        {key: row[key] for key in ("feature", "done", "total")}
        for row in rollup["features"]
    ]
    return [row for row in rows if row["feature"] in names] or rows


def _counts(
    rollup: dict | None, profile_doc: dict | None, question: str = ""
) -> dict | None:
    if not isinstance(rollup, dict):
        return None
    rows = rollup.get("features")
    if not isinstance(rows, list) or any(
        not isinstance(row, dict)
        or not _text(row.get("feature"))
        or type(row.get("done")) is not int
        or type(row.get("total")) is not int
        or not 0 <= row["done"] <= row["total"]
        for row in rows
    ):
        return None
    done, total = rollup.get("done_stories"), rollup.get("total_stories")
    has_totals = type(done) is int and type(total) is int and 0 <= done <= total
    if not rows and not has_totals:
        return None
    selected = _profile_features(profile_doc or {}, rollup)
    target = feature_classifier.match_feature(question)
    targeted = [row for row in selected if row["feature"] == target]
    features = targeted or selected
    if targeted or len(selected) != len(rows) or not has_totals:
        done = sum(row["done"] for row in features)
        total = sum(row["total"] for row in features)
    return {"done": done, "total": total, "features": features}


def _board(backlog: list[dict] | None) -> dict[str, dict]:
    return {
        row["identifier"]: row
        for row in backlog or []
        if isinstance(row, dict) and _text(row.get("identifier"))
    }


def _epic_ids(board: dict[str, dict]) -> set[str]:
    return {_text(row.get("parent")) for row in board.values()} | {
        key
        for key, row in board.items()
        if {"epic", "split-epic"}.intersection(_labels(row))
    }


def _citations(stories: list[dict], board: dict[str, dict]) -> list[dict]:
    result = []

    def cite(kind, row):
        result.append(dict(kind=kind, **_issue(row)))
        text = " ".join(
            str(row.get(field) or "")
            for field in ("description", "notes", "labels", "title", "url")
        )
        result.extend({"kind": "pr", "url": url} for url in _PR_URL.findall(text))

    for story in stories:
        identifier = _text(story.get("identifier"))
        if not identifier:
            continue
        row = {**board.get(identifier, {}), **story}
        cite("story", row)
        parent = _text(row.get("parent"))
        if parent:
            cite("epic", board.get(parent, {"identifier": parent}))
    return result


def _unique_citations(citations: list[dict]) -> list[dict]:
    unique = {}
    for row in citations:
        unique.setdefault((row["kind"], row.get("identifier") or row.get("url")), row)
    return list(unique.values())


def _answer_stories(
    counts: dict, board: dict[str, dict], feature_stories_by_feature: dict | None
) -> list[dict]:
    supplied = feature_stories_by_feature or {}
    selected = {
        row["feature"] for row in counts["features"] if row["total"] > 0
    } - supplied.keys()
    stories = [
        story
        for row in counts["features"]
        for story in supplied.get(row["feature"], [])
    ]
    if selected:
        epics = _epic_ids(board)
        stories.extend(
            row
            for key, row in sorted(board.items())
            if key not in epics
            and normalize_state(row.get("state")) != "Archived"
            and _story_feature(row, row, {}) in selected
        )
    return stories


def answer_profile_progress_question(
    profile: str,
    question: str,
    rollup: dict | None,
    *,
    profile_doc: dict | None = None,
    backlog: list[dict] | None = None,
    feature_stories_by_feature: dict[str, list[dict]] | None = None,
    feed: dict | None = None,
    now: datetime | None = None,
) -> dict:
    profile = profile.strip().casefold()
    counts = _counts(rollup, profile_doc, question)
    result = {
        "profile": profile,
        "question": question,
        "grounded": counts is not None,
        "rollup_available": counts is not None,
        "rollup_stale": counts is None
        or rollup is None
        or is_rollup_stale(rollup, now),
        "counts": counts,
        "citations": [],
        "feed": feed,
    }
    if counts is None or rollup is None:
        return dict(
            result,
            error="rollup_unavailable",
            answer="Progress counts are unavailable because the feature rollup is missing or invalid.",
        )

    features = "; ".join(
        f"{row['feature']} {row['done']}/{row['total']} done"
        for row in counts["features"]
    )
    answer = f"Feature rollup for {profile}: "
    if features:
        answer += features + ". "
    answer += f"Overall {counts['done']}/{counts['total']} stories done."
    if result["rollup_stale"]:
        answer += " The rollup is stale; treat these counts as outdated."

    board = _board(backlog)
    citations = _citations(
        _answer_stories(counts, board, feature_stories_by_feature), board
    )
    if feed:
        answer += " Latest feed: "
        answer += (
            _feed_activity(feed)
            if any(section in feed for section in ("moved", "blocked", "next"))
            else "see the recorded snapshot."
        )
        citations.extend(feed.get("citations") or [])
    return dict(
        result,
        rollup_computed_at=rollup.get("computed_at"),
        answer=answer,
        citations=_unique_citations(citations),
    )


def _feed_activity(feed: dict) -> str:
    return " ".join(
        f"{section.capitalize()}: "
        + (", ".join(row["identifier"] for row in feed.get(section, [])) or "none")
        + "."
        for section in ("moved", "blocked", "next")
    )


def build_profile_progress_feed(
    profile: str,
    *,
    rollup: dict | None,
    profile_doc: dict | None = None,
    backlog: list[dict] | None = None,
    now: datetime | None = None,
) -> dict:
    profile = profile.strip().casefold()
    now = _utc(now or datetime.now(timezone.utc))
    counts = _counts(rollup, profile_doc)
    board = _board(backlog)
    epics = _epic_ids(board)
    stories = []
    for key, row in board.items():
        if key in epics:
            continue
        parent = board.get(_text(row.get("parent")), {})
        owner = (
            _profile_label(row)
            or parse_profile_tag(_text(row.get("title")))
            or _profile_label(parent)
        )
        if owner == profile:
            stories.append(_issue(row))

    def priority(row):
        value = row["priority"]
        return (value is None, value, row["identifier"])

    stories.sort(key=priority)
    moved = []
    blocked = []
    next_up = []
    for story in stories:
        row = board[story["identifier"]]
        state = story["state"]
        if state == "Done":
            moved.append(
                dict(
                    story, completed_at=row.get("completed_at") or row.get("updated_at")
                )
            )
        elif state == "Blocked":
            specs = row.get("specs")
            reasons = _reasons(row.get("blocked_by")) + _reasons(
                specs.get("blocked_by") if isinstance(specs, dict) else None
            )
            blocked.append(dict(story, blocked_by=list(dict.fromkeys(reasons))))
        elif state in ACTIVE_STATES:
            next_up.append(story)
    moved.sort(
        key=lambda row: (
            _timestamp(row["completed_at"])
            or datetime.min.replace(tzinfo=timezone.utc),
            row["identifier"],
        ),
        reverse=True,
    )
    feed = {
        "profile": profile,
        "rollup_available": counts is not None,
        "rollup_stale": counts is None
        or rollup is None
        or is_rollup_stale(rollup, now),
        "counts": counts,
        "moved": moved[:5],
        "blocked": blocked,
        "next": next_up[:5],
    }
    summary = _feed_activity(feed)
    if counts is None:
        summary += " Progress counts are unavailable."
    else:
        summary += f" Feature rollup: {counts['done']}/{counts['total']} stories done."
        if feed["rollup_stale"]:
            summary += " The rollup is stale."
    cited = [board[row["identifier"]] for row in feed["moved"] + blocked + feed["next"]]
    feed.update(summary=summary, citations=_unique_citations(_citations(cited, board)))
    return dict(feed, generated_at=now.isoformat(), fingerprint=_digest(feed))


async def _read(fetch, *args, **kwargs):
    try:
        return await fetch(*args, **kwargs)
    except Exception:
        logger.warning("profile progress read failed: %s", fetch, exc_info=True)
        return None


async def _source(supplied, fetch):
    return await _read(fetch) if supplied is None else supplied


async def get_profile_progress_answer(
    profile: str,
    question: str,
    *,
    rollup: dict | None = None,
    backlog: list[dict] | None = None,
    feature_map: dict[str, str] | None = None,
    profile_doc: dict | None = None,
    include_feed: bool = True,
    now: datetime | None = None,
) -> dict:
    profile = profile.strip().casefold()
    profile_doc = await _resolve_profile(profile, profile_doc=profile_doc)
    rollup, backlog = await asyncio.gather(
        _source(rollup, feature_classifier.rollup_story_features),
        _source(backlog, issue_client.get_backlog),
    )
    counts = _counts(rollup, profile_doc, question)
    feature_stories = {}
    feed = None
    if counts is not None:
        features = [row["feature"] for row in counts["features"] if row["total"] > 0]
        if feature_map is not None:
            feature_stories = {feature: [] for feature in features}
            board = _board(backlog)
            epics = _epic_ids(board)
            for key, story in sorted(board.items()):
                feature = feature_map.get(key)
                if (
                    feature is not None
                    and feature in feature_stories
                    and key not in epics
                    and normalize_state(story.get("state")) != "Archived"
                ):
                    feature_stories[feature].append(story)
        else:
            rows = await asyncio.gather(
                *(
                    _read(feature_classifier.feature_stories, feature)
                    for feature in features
                )
            )
            feature_stories = {
                feature: stories
                for feature, stories in zip(features, rows, strict=True)
                if stories is not None
            }
        if include_feed:
            feed = await get_latest_profile_progress_feed(profile)
    return answer_profile_progress_question(
        profile,
        question,
        rollup,
        profile_doc=profile_doc,
        backlog=backlog,
        feature_stories_by_feature=feature_stories,
        feed=feed,
        now=now,
    )


async def generate_and_record_profile_progress_feed(
    profile: str,
    *,
    rollup: dict | None = None,
    backlog: list[dict] | None = None,
    profile_doc: dict | None = None,
    now: datetime | None = None,
) -> dict:
    profile = profile.strip().casefold()
    profile_doc = await _resolve_profile(profile, profile_doc=profile_doc)
    rollup, backlog = await asyncio.gather(
        _source(rollup, feature_classifier.rollup_story_features),
        _source(backlog, issue_client.get_backlog),
    )
    feed = build_profile_progress_feed(
        profile, rollup=rollup, profile_doc=profile_doc, backlog=backlog, now=now
    )
    item_id = f"{profile}-{feed['generated_at']}-{feed['fingerprint'][:8]}"
    await clio_client.put_item(FEED_APP, item_id, **feed)
    return feed


async def list_profile_progress_feeds(profile: str, limit: int = 10) -> list[dict]:
    profile = profile.strip().casefold()
    await _resolve_profile(profile)
    return await _list_feeds(profile, limit)


async def _list_feeds(profile: str, limit: int) -> list[dict]:
    rows = await _read(clio_client.query_items, FEED_APP, id_prefix=f"{profile}-")
    dated = []
    for row in rows or []:
        if isinstance(row, dict) and row.get("profile") == profile:
            generated = _timestamp(row.get("generated_at"))
            if generated is not None:
                dated.append((generated, row))
    dated.sort(key=lambda entry: entry[0], reverse=True)
    return [row for _, row in dated[:limit]]


async def get_latest_profile_progress_feed(profile: str) -> dict | None:
    items = await _list_feeds(profile.strip().casefold(), 1)
    return items[0] if items else None
