"""Daily retro aggregation and auth guard (scaffold for COM-2242; extended by COM-2237/2238)."""

import hmac
import logging
import os
import statistics
from collections.abc import Mapping
from datetime import date, datetime, timezone
from itertools import chain
from typing import Any, Awaitable, Callable, Iterable

from shared.profiles import DEFAULT_STORY_PROFILE, profile_label
import mnemosyne_client
from config import settings

logger = logging.getLogger(__name__)

RETRO_LABEL = "retro:daily"
_GROOMED_FIELDS = ("grooming_completed_at", "groomed_at", "grooming_completed")
_COMPLETED_FIELDS = ("completed_at", "done_at", "completed")


class RetroAuthError(PermissionError):
    """Raised when HESTIA_API_KEY is missing or invalid."""


def validate_api_key(api_key: str | None) -> str:
    """Validate a provided key against either configured Hestia key."""
    candidates = [
        key for key in (os.environ.get("HESTIA_API_KEY"), settings.api_key) if key
    ]
    if not api_key or not any(
        hmac.compare_digest(api_key.encode(), candidate.encode())
        for candidate in candidates
    ):
        raise RetroAuthError("Missing or invalid HESTIA_API_KEY")
    return api_key


def _iso_day(value: Any) -> str | None:
    if isinstance(value, str):
        if value.endswith("Z"):
            value = value[:-1] + "+00:00"
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if isinstance(value, datetime):
        value = value.date()
    return value.isoformat() if isinstance(value, date) else None


def issues_changed_on(issues: Iterable[Any], day: Any) -> list[str]:
    """Return issue identifiers with a lifecycle or QA timestamp on day."""
    target_day = _iso_day(day)
    if target_day is None:
        return []
    fields = (
        "created_at",
        "started_at",
        "completed_at",
        "grooming_started_at",
        "grooming_completed_at",
        "qa_reviewed_at",
    )
    return [
        identifier
        for issue in issues
        if isinstance(issue, Mapping)
        and isinstance(identifier := issue.get("identifier"), str)
        and identifier
        and any(_iso_day(issue.get(field)) == target_day for field in fields)
    ]


def _issue_key(identifier: Any) -> object:
    return identifier if isinstance(identifier, (str, int)) and identifier else object()


def _parse_iso_timestamp(value: Any) -> datetime | None:
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            return datetime.fromisoformat(text)
        except ValueError:
            return None
    if isinstance(value, datetime):
        return value
    return None


def _pair_duration_seconds(start: Any, end: Any) -> float | None:
    started = _parse_iso_timestamp(start)
    completed = _parse_iso_timestamp(end)
    if started is None or completed is None:
        return None
    try:
        return (completed - started).total_seconds()
    except TypeError:
        return None


def _duration_summary(values: list[float]) -> dict[str, float | None]:
    if len(values) < 2:
        return {"median": None, "mean": None}
    return {"median": statistics.median(values), "mean": statistics.mean(values)}


def compute_duration_stats(
    records: Iterable[Any] = (),
    *,
    grooming_pairs: Iterable[tuple[Any, Any]] | None = None,
    cycle_pairs: Iterable[tuple[Any, Any]] | None = None,
) -> dict[str, Any]:
    """Return median and mean grooming/cycle durations from ISO timestamp pairs.

    Accepts issue records with grooming_started_at/grooming_completed_at and
    started_at/completed_at fields, or explicit grooming_pairs/cycle_pairs.
    Pairs with missing or unparseable endpoints are skipped. Empty or
    single-sample sets yield None without raising.
    """
    grooming_durations: list[float] = []
    cycle_durations: list[float] = []

    if grooming_pairs is not None:
        for pair in grooming_pairs:
            if isinstance(pair, (tuple, list)) and len(pair) == 2:
                duration = _pair_duration_seconds(pair[0], pair[1])
                if duration is not None:
                    grooming_durations.append(duration)
    if cycle_pairs is not None:
        for pair in cycle_pairs:
            if isinstance(pair, (tuple, list)) and len(pair) == 2:
                duration = _pair_duration_seconds(pair[0], pair[1])
                if duration is not None:
                    cycle_durations.append(duration)

    if grooming_pairs is None and cycle_pairs is None:
        for record in records or ():
            if not isinstance(record, Mapping):
                continue
            duration = _pair_duration_seconds(
                record.get("grooming_started_at"), record.get("grooming_completed_at")
            )
            if duration is not None:
                grooming_durations.append(duration)
            duration = _pair_duration_seconds(
                record.get("started_at"), record.get("completed_at")
            )
            if duration is not None:
                cycle_durations.append(duration)

    grooming = _duration_summary(grooming_durations)
    cycle = _duration_summary(cycle_durations)
    return {
        "grooming": grooming,
        "cycle": cycle,
        "grooming_median": grooming["median"],
        "grooming_mean": grooming["mean"],
        "cycle_median": cycle["median"],
        "cycle_mean": cycle["mean"],
    }


duration_statistics = compute_duration_stats
duration_stats = compute_duration_stats


def _lane_from_label_values(value: Any) -> str | None:
    """Extract a lane name from an ``agent:<lane>`` label or label list."""
    if isinstance(value, str):
        values = [value]
    elif isinstance(value, (list, tuple, set)):
        values = [item for item in value if isinstance(item, str)]
    else:
        return None
    for item in values:
        normalized = item.strip()
        if normalized.startswith("agent:"):
            lane = normalized.split(":", 1)[1].strip()
            if lane:
                return lane
    return None


def _lane_from_event(event: Mapping[str, Any]) -> str | None:
    """Extract a lane assignment from a persisted history/lane transition event."""
    field = str(event.get("field") or "").strip().lower()
    if field in {"label", "labels"}:
        return _lane_from_label_values(
            event.get("new_value")
        ) or _lane_from_label_values(event.get("old_value"))
    if field in {"lane", "agent_lane", "agent", "assigned_lane"}:
        value = event.get("new_value")
        if isinstance(value, str) and value.strip():
            raw = value.strip()
            if raw.startswith("agent:"):
                raw = raw.split(":", 1)[1].strip()
            return raw or None
    return None


def compute_lane_throughput(
    issues: Iterable[Any] = (),
    history: Iterable[Any] = (),
    day: str | date | None = None,
    *,
    timestamps: Iterable[Any] = (),
) -> dict[str, int]:
    """Count completed stories per agent lane label for the given day.

    A story's lane comes from its persisted ``agent:<lane>`` label, falling
    back to a persisted lane/label history transition, then agent attribution
    fields, and finally the unlabelled ``homelab`` lane. Only stories
    completed on ``day`` (via completed timestamp fields or history events)
    are counted.
    """
    target_day = _iso_day(day)
    if target_day is None:
        return {}
    completed: dict[object, Mapping[str, Any]] = {}
    for record in chain(issues, timestamps):
        if not isinstance(record, Mapping):
            continue
        key = _issue_key(record.get("identifier"))
        if any(
            _iso_day(record.get(field)) == target_day for field in _COMPLETED_FIELDS
        ):
            completed[key] = record

    lane_by_key: dict[object, str] = {}
    issue_by_key: dict[object, Mapping[str, Any]] = {}
    for record in chain(issues, timestamps):
        if not isinstance(record, Mapping):
            continue
        key = _issue_key(record.get("identifier"))
        if key in completed:
            issue_by_key.setdefault(key, record)
        lane = _lane_from_label_values(record.get("labels"))
        if lane:
            lane_by_key[key] = lane

    for event in history:
        if not isinstance(event, Mapping):
            continue
        identifier = event.get("issue_id") or event.get("identifier")
        key = _issue_key(identifier)
        lane = _lane_from_event(event)
        if lane:
            lane_by_key[key] = lane
        field = event.get("field")
        new_value = event.get("new_value")
        is_completed = field in _COMPLETED_FIELDS
        event_at = next(
            (
                value
                for name in ("at", "created_at", "timestamp")
                if (value := event.get(name)) not in (None, "")
            ),
            None,
        )
        if event_at is None and is_completed:
            event_at = new_value
        if _iso_day(event_at) != target_day:
            continue
        if field == "state":
            is_completed = new_value == "Done"
        if is_completed:
            completed.setdefault(key, {"identifier": identifier})

    counts: dict[str, int] = {}
    for key, record in completed.items():
        issue = issue_by_key.get(key, record)
        lane = lane_by_key.get(key)
        if not lane and isinstance(issue, Mapping):
            for field in ("finished_by_agent", "picked_by_agent"):
                value = issue.get(field)
                if isinstance(value, str) and value.strip():
                    lane = value.strip()
                    break
        lane = lane or "homelab"
        counts[lane] = counts.get(lane, 0) + 1
    return dict(sorted(counts.items()))


lane_throughput = compute_lane_throughput


def build_retro_report(
    issues: Iterable[Any] = (),
    history: Iterable[Any] = (),
    comments: Iterable[Any] = (),
    day: str | date | None = None,
    *,
    timestamps: Iterable[Any] = (),
) -> dict[str, Any]:
    """Count unique groomed and completed issues for the given day without I/O.

    Use issue timestamps and history, not comments. Emit "no data" if neither
    count has a match.
    """
    target_day = _iso_day(day)
    groomed: set[object] = set()
    completed: set[object] = set()
    reworked: set[object] = set()
    priority_mix: dict[str, int] = {}
    went_well: list[str] = []
    went_wrong: list[str] = []
    for record in chain(issues, timestamps):
        if not isinstance(record, Mapping):
            continue
        priority = record.get("priority")
        if (
            isinstance(priority, int)
            and not isinstance(priority, bool)
            and 0 <= priority <= 4
        ):
            priority = f"P{priority}"
        elif isinstance(priority, str):
            priority = priority.strip().upper()
        if isinstance(priority, str) and priority in {"P0", "P1", "P2", "P3", "P4"}:
            priority_mix[priority] = priority_mix.get(priority, 0) + 1
        if target_day is not None:
            identifier = record.get("identifier")
            key = _issue_key(identifier)
            if any(
                _iso_day(record.get(field)) == target_day for field in _GROOMED_FIELDS
            ):
                groomed.add(key)
            if any(
                _iso_day(record.get(field)) == target_day for field in _COMPLETED_FIELDS
            ):
                completed.add(key)
            if _iso_day(record.get("qa_reviewed_at")) == target_day:
                verdict = record.get("qa_verdict")
                if verdict == "pass":
                    reviewer = record.get("qa_reviewer") or "qa"
                    title = record.get("title")
                    bullet = f"{identifier}: QA pass by {reviewer}"
                    went_well.append(f"{bullet} — {title}" if title else bullet)
                elif verdict == "fail":
                    findings = record.get("qa_findings")
                    bullet = f"{identifier}: QA fail"
                    went_wrong.append(
                        f"{bullet} — {findings[:200]}" if findings else bullet
                    )

    if target_day is not None:
        for event in history:
            if not isinstance(event, Mapping):
                continue
            field = event.get("field")
            new_value = event.get("new_value")
            is_groomed = field in _GROOMED_FIELDS
            is_completed = field in _COMPLETED_FIELDS
            event_at = next(
                (
                    value
                    for name in ("at", "created_at", "timestamp")
                    if (value := event.get(name)) not in (None, "")
                ),
                None,
            )
            if event_at is None and (is_groomed or is_completed):
                event_at = new_value
            if _iso_day(event_at) != target_day:
                continue
            if field == "state":
                is_groomed = (
                    event.get("old_value") == "Grooming"
                    and isinstance(new_value, str)
                    and new_value not in ("", "Grooming")
                )
                is_completed = new_value == "Done"
            key = _issue_key(event.get("issue_id") or event.get("identifier"))
            if is_groomed:
                groomed.add(key)
            if is_completed:
                completed.add(key)
            if (
                field == "state"
                and event.get("old_value") in {"In Review", "Done"}
                and new_value == "In Progress"
            ):
                reworked.add(key)

    went_wrong.extend(
        f"{identifier}: reworked (back to In Progress)"
        for identifier in sorted(
            str(key) for key in reworked if isinstance(key, (str, int))
        )
    )
    no_data = not groomed and not completed
    report = {
        "day": target_day,
        "groomed": len(groomed),
        "completed": len(completed),
        "no_data": no_data,
        "line": "no data" if no_data else "",
        "went_well": went_well,
        "went_wrong": went_wrong,
    }
    if reworked:
        report["rework"] = len(reworked)
    if priority_mix:
        report["priority_mix"] = priority_mix
    return report


async def run_retro_daily(
    *,
    api_key: str | None = None,
    day: str | None = None,
    fetch_issues: Callable[[], Awaitable[list[Any]]] | None = None,
    fetch_history: Callable[[], Awaitable[list[Any]]] | None = None,
    fetch_comments: Callable[[], Awaitable[list[Any]]] | None = None,
) -> dict[str, Any]:
    """Validate the Hestia key before fetching data for the daily retro."""
    validate_api_key(api_key)
    if day is None:
        day = date.today().isoformat()
    if fetch_issues is None:
        fetch_issues = mnemosyne_client.get_backlog
    issues = await fetch_issues()
    identifiers = issues_changed_on(issues, day)
    if fetch_history is not None:
        history = await fetch_history()
    else:
        history = (
            await mnemosyne_client.get_issue_history(identifiers=identifiers)
            if identifiers
            else []
        )
    if fetch_comments is not None:
        comments = await fetch_comments()
    else:
        comments = (
            await mnemosyne_client.get_issue_comments(identifiers=identifiers)
            if identifiers
            else []
        )
    return build_retro_report(issues, history, comments, day)


def retro_title(day: date) -> str:
    """Return the per-day retrospective story title."""
    return f"Retro — {day.isoformat()}"


def find_daily_retro_story(issues: list[dict], day: date) -> dict | None:
    """Return the existing retro story for day, or None."""
    title = retro_title(day)
    for issue in issues:
        labels = issue.get("labels") or []
        if issue.get("title") == title and RETRO_LABEL in labels:
            return issue
    return None


async def publish_daily_retro(day: date, description: str) -> dict:
    """Create or update the per-day retro story without duplicating it."""
    issues = await mnemosyne_client.get_backlog()
    existing = find_daily_retro_story(issues, day)
    if existing is not None:
        identifier = existing["identifier"]
        await mnemosyne_client.update_issue(identifier, description=description)
        try:
            await mnemosyne_client.add_comment(
                identifier, f"Retro update for {day.isoformat()}"
            )
        except Exception as exc:
            logger.error("retro story comment failed for %s: %s", identifier, exc)
        logger.info("retro story updated for %s: %s", day.isoformat(), identifier)
        return {"action": "updated", "identifier": identifier}

    created = await mnemosyne_client.create_issue(
        retro_title(day),
        description=description,
        labels=[profile_label(DEFAULT_STORY_PROFILE)],
    )
    identifier = created["identifier"]
    await mnemosyne_client.add_label(identifier, RETRO_LABEL)
    try:
        await mnemosyne_client.add_comment(
            identifier, f"Retro generated for {day.isoformat()}"
        )
    except Exception as exc:
        logger.error("retro story comment failed for %s: %s", identifier, exc)
    logger.info("retro story created for %s: %s", day.isoformat(), identifier)
    return {"action": "created", "identifier": identifier}
