"""Report how long active stories have spent in their current state."""

import logging
import math
from collections.abc import Iterable, Iterator
from datetime import datetime, timezone

import mnemosyne_client
from po import get_backlog
from story_states import normalize_state

logger = logging.getLogger(__name__)

DEFAULT_IN_PROGRESS_HOURS = 48.0
DEFAULT_BLOCKED_HOURS = 24.0
ACTIVE_STATES = {"In Progress", "Blocked"}


def _parse_datetime(value: object) -> datetime | None:
    try:
        if isinstance(value, str):
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if isinstance(value, datetime):
            if value.utcoffset() is None:
                return value.replace(tzinfo=timezone.utc)
            return value.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        pass
    return None


def _validate_threshold(value: float, name: str) -> float:
    message = f"{name} must be a finite number between 0 and 8760"
    if isinstance(value, bool):
        raise ValueError(message)
    try:
        hours = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(message) from exc
    if not math.isfinite(hours) or not 0 <= hours <= 8760:
        raise ValueError(message)
    return hours


def _state_since_from_history(
    identifier: str, current_state: str, history: Iterable[dict]
) -> tuple[str | None, str | None]:
    changes = []
    for entry in history:
        if (
            not isinstance(entry, dict)
            or (entry.get("issue_id") or entry.get("identifier")) != identifier
            or entry.get("field") != "state"
        ):
            continue
        raw_at = entry.get("at")
        if (at := _parse_datetime(raw_at)) is not None:
            changes.append((at, raw_at, entry.get("new_value")))
    if changes:
        changes.sort(key=lambda change: change[0])
        _, raw_at, state = changes[-1]
        if isinstance(state, str) and normalize_state(state) == current_state:
            return raw_at if isinstance(raw_at, str) else raw_at.isoformat(), "history"
    return None, None


def _fallback_since(story: dict, current_state: str) -> tuple[str | None, str | None]:
    fields = (
        ("picked_at", "started_at", "updated_at", "created_at")
        if current_state == "In Progress"
        else ("updated_at", "picked_at", "started_at", "created_at")
    )
    for field in fields:
        value = story.get(field)
        if _parse_datetime(value) is not None:
            return value if isinstance(value, str) else value.isoformat(), field
    return None, "unavailable"


def _active_stories(stories: list[dict]) -> Iterator[tuple[dict, str]]:
    parent_ids = {story.get("parent") for story in stories if story.get("parent")}
    for story in stories:
        identifier = story.get("identifier")
        state = normalize_state(story.get("state"))
        if identifier and identifier not in parent_ids and state in ACTIVE_STATES:
            yield story, state


def build_wip_aging_report(
    stories: Iterable[dict],
    *,
    history: Iterable[dict] | None = None,
    in_progress_hours: float = DEFAULT_IN_PROGRESS_HOURS,
    blocked_hours: float = DEFAULT_BLOCKED_HOURS,
    sort: str = "needs_attention",
    now: datetime | str | None = None,
) -> dict:
    in_progress_hours = _validate_threshold(in_progress_hours, "in_progress_hours")
    blocked_hours = _validate_threshold(blocked_hours, "blocked_hours")
    if sort not in ("needs_attention", "age", "state"):
        raise ValueError("sort must be one of: needs_attention, age, state")
    generated_at = datetime.now(timezone.utc) if now is None else _parse_datetime(now)
    if generated_at is None:
        raise ValueError("now must be a valid ISO timestamp or datetime")

    history = list(history) if history is not None else []
    items = []
    for story, state in _active_stories(list(stories)):
        identifier = story["identifier"]
        state_since, source = _state_since_from_history(identifier, state, history)
        if state_since is None:
            state_since, source = _fallback_since(story, state)
        since = _parse_datetime(state_since)
        age_hours = age_days = None
        if since is not None:
            age_seconds = max(0, (generated_at - since).total_seconds())
            age_hours = round(age_seconds / 3600, 2)
            age_days = round(age_seconds / 86400, 2)
        threshold = in_progress_hours if state == "In Progress" else blocked_hours
        items.append(
            {
                "identifier": identifier,
                "title": story.get("title") or "",
                "state": state,
                "priority": story.get("priority"),
                "url": story.get("url"),
                "agent": story.get("picked_by_agent")
                or story.get("agent")
                or story.get("finished_by_agent"),
                "state_since": state_since,
                "state_since_source": source or "unavailable",
                "age_hours": age_hours,
                "age_days": age_days,
                "threshold_hours": threshold,
                "needs_attention": age_hours is not None and age_hours >= threshold,
            }
        )

    def sort_key(item: dict) -> tuple:
        age = item["age_hours"]
        age_key = (-age if age is not None else math.inf, item["identifier"])
        if sort == "age":
            return age_key
        attention_key = (not item["needs_attention"], *age_key)
        return (item["state"], *attention_key) if sort == "state" else attention_key

    items.sort(key=sort_key)
    return {
        "generated_at": generated_at.isoformat(),
        "thresholds": {
            "in_progress_hours": in_progress_hours,
            "blocked_hours": blocked_hours,
        },
        "sort": sort,
        "items": items,
        "summary": {
            "total": len(items),
            "in_progress": sum(item["state"] == "In Progress" for item in items),
            "blocked": sum(item["state"] == "Blocked" for item in items),
            "needs_attention": sum(item["needs_attention"] for item in items),
            "oldest_age_hours": max(
                (item["age_hours"] for item in items if item["age_hours"] is not None),
                default=None,
            ),
        },
    }


async def wip_aging_report(
    *,
    in_progress_hours: float = DEFAULT_IN_PROGRESS_HOURS,
    blocked_hours: float = DEFAULT_BLOCKED_HOURS,
    sort: str = "needs_attention",
    now: datetime | str | None = None,
) -> dict:
    backlog = await get_backlog()
    active_ids = [story["identifier"] for story, _ in _active_stories(backlog)]
    history = []
    if active_ids:
        try:
            history = await mnemosyne_client.get_issue_history(identifiers=active_ids)
        except Exception as exc:
            logger.warning(
                "failed to fetch issue history for WIP aging report: %s", exc
            )
    return build_wip_aging_report(
        backlog,
        history=history,
        in_progress_hours=in_progress_hours,
        blocked_hours=blocked_hours,
        sort=sort,
        now=now,
    )
