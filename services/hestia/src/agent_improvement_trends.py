"""Time-bucketed agent self-improvement trends (COM-45).

Aggregates the outcome log, lessons, objectives and role-specific performance
events into day/week/month buckets for the admin self-improvement UI.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from agent_lessons import list_lessons
from agent_objectives import ROLE_CATALOG, get_effective_objectives, resolve_profile
from agent_outcomes import list_outcomes
from agent_performance import (
    PERFORMANCE_APP,
    ROLE_PERFORMANCE_METRICS,
    compute_agent_metrics,
)
from clio_client import query_items

logger = logging.getLogger(__name__)

RANGE_DAYS = "days"
RANGE_WEEKS = "weeks"
RANGE_MONTHS = "months"
RANGE_SPECS: dict[str, dict] = {
    RANGE_DAYS: {"unit": "day", "periods": 14},
    RANGE_WEEKS: {"unit": "week", "periods": 12},
    RANGE_MONTHS: {"unit": "month", "periods": 12},
}
MAX_TREND_OUTCOMES = 1000

# Keywords used to map a profile's in_scope entries to the agents that serve it.
AGENT_PROFILE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "seo": ("seo", "search", "visibility", "site", "marketing", "content"),
    "content-strategist": (
        "content",
        "positioning",
        "brand",
        "case stud",
        "site",
        "writing",
        "copy",
    ),
    "blog-writer": ("content", "blog", "writing", "brand"),
    "youtube-script": ("content", "video", "youtube", "script", "brand"),
    "marketing": (
        "marketing",
        "lead",
        "conversion",
        "brand",
        "contact",
        "subscriber",
    ),
    "ux-designer": (
        "ux",
        "design",
        "experience",
        "site",
        "portfolio",
        "console",
        "interface",
        "brand",
    ),
    "code-analyst": (
        "code",
        "microservice",
        "platform",
        "reliability",
        "observability",
        "security",
        "delivery automation",
        "internal operations",
        "console",
        "cluster",
        "kubernetes",
    ),
    "product-owner": (
        "internal operations",
        "delivery automation",
        "platform maturity",
        "backlog",
        "planning",
        "console",
        "projects",
    ),
    "quality-analyst": (
        "reliability",
        "platform maturity",
        "security",
        "quality",
        "console",
        "delivery automation",
    ),
    "oracle": (
        "positioning",
        "brand",
        "case stud",
        "personal brand",
        "projects",
        "strategy",
        "platform maturity",
    ),
    "sophia": ("knowledge", "internal operations", "support", "console", "documentation"),
    "qa": ("knowledge", "documentation", "console", "internal operations", "support"),
}


def _now(now: datetime | None = None) -> datetime:
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        return current.replace(tzinfo=timezone.utc)
    return current.astimezone(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def _parse_iso(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _strip(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _field(item: object, name: str, default=None):
    if isinstance(item, dict):
        return item.get(name, default)
    return getattr(item, name, default)


def enabled_agents_for_profile(
    in_scope: list[str] | None,
    candidates: list[str] | None = None,
) -> list[str]:
    """Return the agents enabled by a profile's in_scope entries.

    When the profile has no explicit scope entries, every candidate agent is
    enabled (matching the frontend's profile scope fallback).
    """
    names = [n for n in (candidates or sorted(ROLE_CATALOG)) if n]
    entries = [
        str(entry).strip().lower()
        for entry in (in_scope or [])
        if str(entry).strip() and not str(entry).strip().lower().startswith(("route:", "param:", "focus:"))
    ]
    if not entries:
        return sorted(names)
    enabled = []
    for name in sorted(set(names)):
        keywords = AGENT_PROFILE_KEYWORDS.get(name, (name.lower(), name.replace("-", " ").lower()))
        if any(entry in keywords or keyword in entry for entry in entries for keyword in keywords):
            enabled.append(name)
    return enabled


def _bucket_start(value: datetime, unit: str) -> datetime:
    day = value.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    if unit == "day":
        return day
    if unit == "week":
        return day - timedelta(days=day.weekday())
    return day.replace(day=1)


def _bucket_label(value: datetime, unit: str) -> str:
    if unit == "day":
        return value.date().isoformat()
    if unit == "week":
        iso = value.isocalendar()
        return f"{iso.year}-W{iso.week:02d}"
    return f"{value.year:04d}-{value.month:02d}"


def _previous_month(value: datetime) -> datetime:
    first = value.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if first.month == 1:
        return first.replace(year=first.year - 1, month=12)
    return first.replace(month=first.month - 1)


def _bucket_starts(current: datetime, unit: str, periods: int) -> list[datetime]:
    this_start = _bucket_start(current, unit)
    starts = [this_start]
    cursor = this_start
    for _ in range(periods - 1):
        if unit == "day":
            cursor = cursor - timedelta(days=1)
        elif unit == "week":
            cursor = cursor - timedelta(days=7)
        else:
            cursor = _previous_month(cursor)
        starts.append(cursor)
    return list(reversed(starts))


def _bucket_end(start: datetime, unit: str) -> datetime:
    if unit == "day":
        return start + timedelta(days=1)
    if unit == "week":
        return start + timedelta(days=7)
    if start.month == 12:
        return start.replace(year=start.year + 1, month=1)
    return start.replace(month=start.month + 1)


def _bucket_for(timestamp: datetime, starts: list[datetime], unit: str) -> str | None:
    if not starts:
        return None
    if timestamp < starts[0]:
        return None
    if timestamp >= _bucket_end(starts[-1], unit):
        return None
    for start in starts:
        if start <= timestamp < _bucket_end(start, unit):
            return _bucket_label(start, unit)
    return None


def _rate(accepted: int, rejected: int) -> float | None:
    total = accepted + rejected
    return round(accepted / total, 4) if total else None


def _quality(accepted: int, rejected: int, correct: int, incorrect: int) -> float | None:
    total = accepted + rejected + correct + incorrect
    if not total:
        return None
    return round((accepted + correct) / total, 4)


def _bucketize_agent(
    agent_id: str,
    outcomes: list,
    lessons: list,
    events: list,
    *,
    unit: str,
    periods: int,
    now: datetime,
) -> list[dict]:
    starts = _bucket_starts(now, unit, periods)
    buckets = {
        _bucket_label(start, unit): {
            "label": _bucket_label(start, unit),
            "start": _iso(start),
            "end": _iso(_bucket_end(start, unit)),
            "accepted": 0,
            "rejected": 0,
            "correct": 0,
            "incorrect": 0,
            "suggestions_made": 0,
            "lessons_learned": 0,
            "objectives_met": 0,
        }
        for start in starts
    }
    for outcome in outcomes:
        timestamp = _parse_iso(_field(outcome, "timestamp") or _field(outcome, "created_at"))
        if timestamp is None:
            continue
        label = _bucket_for(timestamp, starts, unit)
        if label is None:
            continue
        bucket = buckets[label]
        bucket["suggestions_made"] += 1
        signal = _strip(_field(outcome, "signal")).lower()
        if signal in ("accepted", "correct"):
            bucket["accepted" if signal == "accepted" else "correct"] += 1
        elif signal in ("rejected", "incorrect"):
            bucket["rejected" if signal == "rejected" else "incorrect"] += 1
    for lesson in lessons:
        if not isinstance(lesson, dict):
            continue
        timestamp = _parse_iso(lesson.get("created_at") or lesson.get("updated_at"))
        if timestamp is None:
            continue
        label = _bucket_for(timestamp, starts, unit)
        if label is not None:
            buckets[label]["lessons_learned"] += 1
    for event in events:
        if not isinstance(event, dict):
            continue
        if _strip(event.get("metric_key")).lower() not in {
            "objective_met",
            "objective_achieved",
        }:
            continue
        timestamp = _parse_iso(event.get("timestamp") or event.get("created_at"))
        if timestamp is None:
            continue
        label = _bucket_for(timestamp, starts, unit)
        if label is not None:
            try:
                buckets[label]["objectives_met"] += int(event.get("value", 1) or 0)
            except (TypeError, ValueError):
                buckets[label]["objectives_met"] += 1

    lessons_cumulative = 0
    suggestions_cumulative = 0
    result = []
    lesson_times = [
        _parse_iso(lesson.get("created_at") or lesson.get("updated_at"))
        for lesson in lessons
        if isinstance(lesson, dict)
    ]
    outcome_times = [
        _parse_iso(_field(outcome, "timestamp") or _field(outcome, "created_at"))
        for outcome in outcomes
    ]
    for start in starts:
        label = _bucket_label(start, unit)
        bucket = buckets[label]
        end = _bucket_end(start, unit)
        lessons_cumulative = sum(
            1 for timestamp in lesson_times if timestamp is not None and timestamp < end
        )
        suggestions_cumulative = sum(
            1 for timestamp in outcome_times if timestamp is not None and timestamp < end
        )
        accepted = bucket["accepted"]
        rejected = bucket["rejected"]
        correct = bucket["correct"]
        incorrect = bucket["incorrect"]
        result.append(
            {
                **bucket,
                "feedback_total": accepted + rejected + correct + incorrect,
                "success_total": accepted + rejected,
                "success_rate": _rate(accepted, rejected),
                "outcome_quality_score": _quality(accepted, rejected, correct, incorrect),
                "lessons_cumulative": lessons_cumulative,
                "suggestions_cumulative": suggestions_cumulative,
            }
        )
    return result


def _agent_lessons_summary(lessons: list) -> list[dict]:
    items = []
    for lesson in lessons:
        if not isinstance(lesson, dict):
            continue
        items.append(
            {
                "id": _strip(lesson.get("id")),
                "text": _strip(lesson.get("text")),
                "status": _strip(lesson.get("status")) or "active",
                "created_at": _strip(lesson.get("created_at")) or None,
                "retired_at": _strip(lesson.get("retired_at")) or None,
                "hit_count": lesson.get("hit_count") if isinstance(lesson.get("hit_count"), (int, float)) else 0,
            }
        )
    items.sort(key=lambda i: str(i.get("created_at") or ""), reverse=True)
    return items


def _suggestions_summary(outcomes: list) -> list[dict]:
    items = []
    for outcome in outcomes:
        items.append(
            {
                "id": _strip(_field(outcome, "id")),
                "source": _strip(_field(outcome, "source")),
                "signal": _strip(_field(outcome, "signal")),
                "timestamp": _strip(_field(outcome, "timestamp")) or None,
                "evidence": _strip(_field(outcome, "evidence")),
            }
        )
    items.sort(key=lambda i: str(i.get("timestamp") or ""), reverse=True)
    return items


def _objectives_summary(effective: dict, events: list) -> tuple[list[dict], int]:
    objectives = []
    met = 0
    for entry in effective.get("objectives") or []:
        if not isinstance(entry, dict):
            continue
        is_met = entry.get("met") is True or entry.get("achieved") is True or _strip(
            entry.get("status")
        ).lower() in {"met", "achieved", "completed", "done"}
        if is_met:
            met += 1
        objectives.append(
            {
                "text": _strip(entry.get("text")),
                "metric": _strip(entry.get("metric")) or None,
                "source": _strip(entry.get("source")),
                "met": is_met,
            }
        )
    for event in events:
        if not isinstance(event, dict):
            continue
        if _strip(event.get("metric_key")).lower() in {"objective_met", "objective_achieved"}:
            try:
                met += int(event.get("value", 1) or 0)
            except (TypeError, ValueError):
                met += 1
    return objectives, met


async def build_improvement_trends(
    agents: list[str] | None = None,
    *,
    profile: str | None = None,
    range_name: str = RANGE_WEEKS,
    now: datetime | None = None,
) -> dict:
    """Build per-agent self-improvement trend data for the admin UI."""
    if range_name not in RANGE_SPECS:
        raise ValueError("range must be one of days, weeks, months")
    spec = RANGE_SPECS[range_name]
    unit = spec["unit"]
    periods = spec["periods"]
    current = _now(now)
    profile_name: str | None = None
    in_scope: list[str] | None = None
    if profile:
        profile_name, profile_data = await resolve_profile(profile)
        in_scope = [
            str(item)
            for item in (profile_data.get("in_scope") or [])
            if isinstance(item, str)
        ]

    errors: list[str] = []
    try:
        all_outcomes = list(
            await list_outcomes(limit=MAX_TREND_OUTCOMES)
        )
    except Exception as exc:  # noqa: BLE001 — trends fail soft
        logger.warning("could not load outcomes for improvement trends: %s", exc)
        all_outcomes = []
        errors.append("outcomes unavailable")
    try:
        all_events = await query_items(PERFORMANCE_APP)
        all_events = [e for e in (all_events or []) if isinstance(e, dict)]
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not load performance events for trends: %s", exc)
        all_events = []
        errors.append("performance events unavailable")

    by_agent: dict[str, list] = defaultdict(list)
    for outcome in all_outcomes:
        agent_id = _strip(_field(outcome, "agent_id"))
        if agent_id:
            by_agent[agent_id].append(outcome)
    events_by_agent: dict[str, list] = defaultdict(list)
    for event in all_events:
        agent_id = _strip(event.get("agent_id"))
        if agent_id:
            events_by_agent[agent_id].append(event)

    candidates = [n for n in (agents or []) if _strip(n)] or list(ROLE_CATALOG)
    for discovered in list(by_agent) + list(events_by_agent):
        if discovered not in candidates:
            candidates.append(discovered)
    if in_scope is not None:
        names = enabled_agents_for_profile(in_scope, candidates)
    else:
        names = sorted(set(candidates))

    items = []
    for agent_id in names:
        agent_outcomes = by_agent.get(agent_id, [])
        agent_events = events_by_agent.get(agent_id, [])
        try:
            lessons = list(await list_lessons(agent_id))
        except Exception as exc:  # noqa: BLE001
            logger.warning("could not load lessons for trends %s: %s", agent_id, exc)
            lessons = []
            if "lessons unavailable" not in errors:
                errors.append("lessons unavailable")
        try:
            effective = await get_effective_objectives(agent_id, profile_name)
            objectives, objectives_met = _objectives_summary(effective, agent_events)
        except Exception as exc:  # noqa: BLE001
            logger.warning("could not load objectives for trends %s: %s", agent_id, exc)
            effective = {}
            objectives, objectives_met = _objectives_summary({}, agent_events)
            if "objectives unavailable" not in errors:
                errors.append("objectives unavailable")
        metrics = compute_agent_metrics(
            agent_id,
            agent_outcomes,
            lessons=lessons,
            objectives=effective.get("objectives") or [],
            performance_events=[
                e for e in agent_events if e.get("profile") in (None, "", profile_name)
            ],
            profile=profile_name,
        )
        role_metric = dict(ROLE_PERFORMANCE_METRICS.get(agent_id, {}))
        items.append(
            {
                "agent_id": agent_id,
                "profile": profile_name,
                "role_metric": {**role_metric, "value": metrics["role_metric_value"]},
                "metrics": metrics["metrics"],
                "success_rate": metrics["success_rate"],
                "outcome_quality_score": metrics["outcome_quality_score"],
                "lessons_applied": metrics["lessons_applied"],
                "objectives_met": objectives_met,
                "objectives_total": len(objectives),
                "objectives": objectives,
                "lessons": _agent_lessons_summary(lessons),
                "suggestions": _suggestions_summary(agent_outcomes),
                "suggestion_count": len(agent_outcomes),
                "buckets": _bucketize_agent(
                    agent_id,
                    agent_outcomes,
                    lessons,
                    agent_events,
                    unit=unit,
                    periods=periods,
                    now=current,
                ),
            }
        )
    return {
        "generated_at": _iso(current),
        "range": range_name,
        "bucket_unit": unit,
        "period_count": periods,
        "profile": profile_name,
        "enabled_agents": names,
        "agent_count": len(items),
        "total": len(items),
        "items": items,
        "errors": errors,
    }
