"""Role-specific performance metrics for Hestia agents (COM-44).

Metrics are derived from the agent outcome log, lessons, objectives and
role-specific performance events. Events are persisted in Clio KV
(app ``agent-performance``) so metrics survive restarts and work on both the
DynamoDB and PostgreSQL Clio backends.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from agent_lessons import list_lessons
from agent_objectives import ROLE_CATALOG, get_effective_objectives, resolve_agent
from agent_outcomes import list_outcomes
from clio_client import put_item, query_items

logger = logging.getLogger(__name__)

PERFORMANCE_APP = "agent-performance"
AGENT_PERFORMANCE_APP = PERFORMANCE_APP
DEFAULT_OUTCOME_LIMIT = 200
FEEDBACK_SIGNALS = frozenset({"accepted", "rejected", "correct", "incorrect"})
SUCCESS_SIGNALS = frozenset({"accepted", "rejected"})
POSITIVE_SIGNALS = frozenset({"accepted", "correct"})
NEGATIVE_SIGNALS = frozenset({"rejected", "incorrect"})

# Every agent has a primary role-specific metric.
ROLE_PERFORMANCE_METRICS: dict[str, dict[str, str]] = {
    "seo": {
        "key": "search_visibility_improvements",
        "label": "Search visibility improvements",
        "description": "Search-visibility fixes proposed or landed for the site profiles",
        "unit": "improvements",
    },
    "content-strategist": {
        "key": "content_improvements",
        "label": "Content improvements",
        "description": "Message clarity, structure and content improvements proposed",
        "unit": "improvements",
    },
    "code-analyst": {
        "key": "code_quality_improvements",
        "label": "Code quality improvements",
        "description": "Code-level findings, fixes and quality improvements identified",
        "unit": "improvements",
    },
    "ux-designer": {
        "key": "ux_improvements",
        "label": "UX improvements",
        "description": "Visual and experience improvements proposed or landed",
        "unit": "improvements",
    },
    "product-owner": {
        "key": "backlog_decisions",
        "label": "Backlog decisions accepted",
        "description": "Prioritization and acceptance-criteria decisions accepted",
        "unit": "decisions",
    },
    "quality-analyst": {
        "key": "qa_verifications",
        "label": "Stories verified",
        "description": "Stories independently verified and signed off",
        "unit": "verifications",
    },
    "sophia": {
        "key": "assisted_requests",
        "label": "Requests assisted",
        "description": "Requests routed or answered through Ask Sophia",
        "unit": "requests",
    },
    "blog-writer": {
        "key": "content_deliverables",
        "label": "Blog content delivered",
        "description": "Blog drafts and publication-ready articles delivered",
        "unit": "articles",
    },
    "youtube-script": {
        "key": "scripts_delivered",
        "label": "Video scripts delivered",
        "description": "Presenter-ready video scripts delivered",
        "unit": "scripts",
    },
    "marketing": {
        "key": "lead_outcomes",
        "label": "Lead and subscriber outcomes",
        "description": "Lead, contact and subscriber workflows supported",
        "unit": "outcomes",
    },
    "oracle": {
        "key": "decisions_guided",
        "label": "Decisions guided",
        "description": "Guideline-grounded business decisions and recommendations",
        "unit": "decisions",
    },
    "qa": {
        "key": "grounded_answers",
        "label": "Grounded answers",
        "description": "Questions answered from trusted wiki knowledge",
        "unit": "answers",
    },
}
# Keep only real catalog agents and ensure every catalog role has a metric.
for _agent_id in ROLE_CATALOG:
    ROLE_PERFORMANCE_METRICS.setdefault(
        _agent_id,
        {
            "key": f"{_agent_id.replace('-', '_')}_improvements",
            "label": f"{_agent_id.replace('-', ' ').title()} improvements",
            "description": f"Role-specific improvements for {_agent_id}",
            "unit": "improvements",
        },
    )


def _strip(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _field(item: object, name: str, default: Any = None) -> Any:
    if isinstance(item, dict):
        return item.get(name, default)
    return getattr(item, name, default)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _canonical(agent_id: str) -> tuple[str, dict]:
    name = _strip(agent_id)
    if not name:
        raise ValueError("agent_id is required")
    return resolve_agent(name)


def role_metric_for(agent_id: str) -> dict[str, str]:
    """Return the primary role-specific metric definition for an agent."""
    canonical, _ = _canonical(agent_id)
    return dict(ROLE_PERFORMANCE_METRICS[canonical])


def _feedback_counts(outcomes: list) -> dict:
    accepted = rejected = correct = incorrect = 0
    for outcome in outcomes:
        signal = _strip(_field(outcome, "signal")).lower()
        if signal == "accepted":
            accepted += 1
        elif signal == "rejected":
            rejected += 1
        elif signal == "correct":
            correct += 1
        elif signal == "incorrect":
            incorrect += 1
    success_total = accepted + rejected
    quality_total = accepted + rejected + correct + incorrect
    positive = accepted + correct
    negative = rejected + incorrect
    success_rate = round(accepted / success_total, 4) if success_total else None
    quality_score = round(positive / quality_total, 4) if quality_total else None
    return {
        "accepted": accepted,
        "rejected": rejected,
        "correct": correct,
        "incorrect": incorrect,
        "feedback_total": quality_total,
        "success_total": success_total,
        "success_rate": success_rate,
        "acceptance_rate": success_rate,
        "outcome_quality_score": quality_score,
        "outcome_quality_score_percent": (
            round(quality_score * 100, 2) if quality_score is not None else None
        ),
        "outcome_quality": quality_score,
    }


def _count_lessons_applied(lessons: list | None) -> dict:
    items = list(lessons or [])
    numeric = 0.0
    used_numeric = False
    applied_flags = 0
    used_flags = False
    active = 0
    for lesson in items:
        if not isinstance(lesson, dict):
            continue
        for key in ("times_applied", "applied_count"):
            value = lesson.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                numeric += value
                used_numeric = True
        if "applied" in lesson:
            used_flags = True
            if lesson.get("applied"):
                applied_flags += 1
        status = _strip(lesson.get("status")).lower()
        if status in ("", "active"):
            active += 1
    if used_numeric:
        applied = int(numeric)
    elif used_flags:
        applied = applied_flags
    else:
        applied = active
    return {
        "lessons_applied": applied,
        "lessons_active": active,
        "lessons_total": len(items),
    }


def _count_objectives(objectives: list | None, events: list | None) -> dict:
    items = list(objectives or [])
    met = 0
    for objective in items:
        if not isinstance(objective, dict):
            continue
        if objective.get("met") is True or objective.get("achieved") is True:
            met += 1
            continue
        if _strip(objective.get("status")).lower() in {
            "met",
            "achieved",
            "completed",
            "done",
        }:
            met += 1
    event_met = 0
    for event in events or []:
        if not isinstance(event, dict):
            continue
        key = _strip(event.get("metric_key")).lower()
        if key in {"objective_met", "objective_achieved"}:
            try:
                event_met += int(event.get("value", 1) or 0)
            except (TypeError, ValueError):
                event_met += 1
    return {
        "objectives_met": met + event_met,
        "objectives_total": len(items),
    }


def _role_metric_value(metric_key: str, events: list | None) -> float:
    total: float = 0
    for event in events or []:
        if not isinstance(event, dict):
            continue
        key = _strip(event.get("metric_key") or event.get("metric"))
        if key != metric_key:
            continue
        value = event.get("value", event.get("delta", 1))
        try:
            total += float(value)
        except (TypeError, ValueError):
            continue
    return int(total) if total.is_integer() else total


def compute_agent_metrics(
    agent_id: str,
    outcomes: list | None = None,
    *,
    lessons: list | None = None,
    objectives: list | None = None,
    performance_events: list | None = None,
    profile: str | None = None,
) -> dict:
    """Compute the performance metrics for one agent from its raw records."""
    canonical, _ = _canonical(agent_id)
    outcomes = list(outcomes or [])
    events = [e for e in (performance_events or []) if isinstance(e, dict)]
    role_metric = ROLE_PERFORMANCE_METRICS[canonical]
    feedback = _feedback_counts(outcomes)
    lesson_metrics = _count_lessons_applied(lessons)
    objective_metrics = _count_objectives(objectives, events)
    role_value = _role_metric_value(role_metric["key"], events)
    metrics = {
        "agent_id": canonical,
        "profile": profile,
        "total_outcomes": len(outcomes),
        **feedback,
        **lesson_metrics,
        **objective_metrics,
        "role_metric_key": role_metric["key"],
        "role_metric_label": role_metric["label"],
        "role_metric_value": role_value,
        "role_metric_unit": role_metric.get("unit", ""),
    }
    return {
        **metrics,
        "metrics": dict(metrics),
        "role_metric": {
            **role_metric,
            "value": role_value,
        },
    }


def _normalize_event(
    agent_id: str,
    metric_key: str | None = None,
    value: float = 1,
    *,
    profile: str | None = None,
    details: dict | None = None,
    timestamp: str | None = None,
) -> dict:
    canonical, _ = _canonical(agent_id)
    role_metric = ROLE_PERFORMANCE_METRICS[canonical]
    key = _strip(metric_key) or role_metric["key"]
    allowed = {role_metric["key"], "objective_met", "objective_achieved"}
    if key not in allowed:
        raise ValueError(
            f"unknown metric '{key}' for {canonical}; expected one of {sorted(allowed)}"
        )
    try:
        numeric_value = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("metric value must be numeric") from exc
    if numeric_value.is_integer():
        numeric_value = int(numeric_value)
    ts = _strip(timestamp) or _now()
    event_id = f"{canonical}#{ts}#{uuid4().hex[:8]}"
    return {
        "id": event_id,
        "agent_id": canonical,
        "metric_key": key,
        "value": numeric_value,
        "profile": _strip(profile) or None,
        "details": dict(details or {}),
        "timestamp": ts,
        "created_at": ts,
    }


async def record_performance_event(
    agent_id: str,
    metric_key: str | None = None,
    value: float = 1,
    *,
    profile: str | None = None,
    details: dict | None = None,
    timestamp: str | None = None,
) -> dict:
    """Persist a role-specific performance event in Clio KV and return it."""
    event = _normalize_event(
        agent_id,
        metric_key,
        value,
        profile=profile,
        details=details,
        timestamp=timestamp,
    )
    await put_item(PERFORMANCE_APP, event["id"], **event)
    logger.info(
        "recorded performance event %s for %s: %s=%s",
        event["id"],
        event["agent_id"],
        event["metric_key"],
        event["value"],
    )
    return event


record_metric = record_performance_event
record_role_metric = record_performance_event


async def list_performance_events(
    *,
    agent_id: str | None = None,
    metric_key: str | None = None,
    profile: str | None = None,
) -> list[dict]:
    """List stored performance events, newest first, filtered optionally."""
    try:
        items = await query_items(PERFORMANCE_APP)
    except Exception as exc:  # noqa: BLE001 - metrics fail soft
        logger.warning("could not query agent performance events: %s", exc)
        return []
    items = [i for i in items if isinstance(i, dict)]
    if agent_id:
        canonical, _ = _canonical(agent_id)
        items = [i for i in items if i.get("agent_id") == canonical]
    if metric_key:
        items = [i for i in items if i.get("metric_key") == metric_key]
    if profile:
        items = [i for i in items if i.get("profile") == profile]
    items.sort(key=lambda i: str(i.get("timestamp") or i.get("created_at") or ""), reverse=True)
    return items


async def _load_agent_inputs(agent_id: str, profile: str | None = None) -> dict:
    canonical, _ = _canonical(agent_id)
    errors: list[str] = []
    outcomes: list = []
    lessons: list = []
    objectives: list = []
    events: list = []
    try:
        outcomes = list(await list_outcomes(agent_id=canonical, limit=DEFAULT_OUTCOME_LIMIT))
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not load outcomes for %s: %s", canonical, exc)
        errors.append("outcomes unavailable")
    try:
        lessons = list(await list_lessons(canonical))
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not load lessons for %s: %s", canonical, exc)
        errors.append("lessons unavailable")
    try:
        effective = await get_effective_objectives(canonical, profile)
        objectives = list(effective.get("objectives") or [])
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not load objectives for %s: %s", canonical, exc)
        errors.append("objectives unavailable")
    events = await list_performance_events(agent_id=canonical, profile=profile)
    return {
        "agent_id": canonical,
        "outcomes": outcomes,
        "lessons": lessons,
        "objectives": objectives,
        "events": events,
        "errors": errors,
    }


async def build_agent_performance(
    agent_id: str, profile: str | None = None
) -> dict:
    """Build performance metrics for one agent, fail-soft per source."""
    canonical, _ = _canonical(agent_id)
    inputs = await _load_agent_inputs(canonical, profile)
    result = compute_agent_metrics(
        canonical,
        inputs["outcomes"],
        lessons=inputs["lessons"],
        objectives=inputs["objectives"],
        performance_events=inputs["events"],
        profile=profile,
    )
    result["errors"] = inputs["errors"]
    return result


async def build_performance_summary(
    agents: list[str] | None = None, profile: str | None = None
) -> dict:
    """Build performance metrics for a set of agents (defaults to all roles)."""
    if agents:
        names = []
        for name in agents:
            canonical, _ = _canonical(name)
            if canonical not in names:
                names.append(canonical)
    else:
        names = sorted(ROLE_CATALOG)
    items = []
    for name in names:
        try:
            items.append(await build_agent_performance(name, profile))
        except Exception as exc:  # noqa: BLE001 - one agent failure should not blank all
            logger.warning("could not build performance for %s: %s", name, exc)
            items.append(
                compute_agent_metrics(name, [], profile=profile)
                | {"errors": ["performance unavailable"]}
            )
    return {
        "generated_at": _now(),
        "profile": profile,
        "agent_count": len(items),
        "total": len(items),
        "items": items,
    }
