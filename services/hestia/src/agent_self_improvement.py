"""Agent self-improvement guardrails: metrics summary, digest state and alerts."""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from agent_lessons import (
    AGENT_LESSONS_APP,
    MAX_LESSONS,
    SCOPE_SHARED,
    STATUS_ACTIVE,
    STATUS_RETIRED,
    _coerce_lessons,
)
from agent_metrics import observe_agent_state, observe_digest_run
from agent_outcomes import FEEDBACK_SIGNALS, list_outcomes
from clio_client import get_item_strict as get_item
from clio_client import put_item, query_items
from push import send_notification

DIGEST_STATE_APP = "agent-digest-state"
DIGEST_JOB_AGENT = "__digest_job__"
ALERT_STATE_APP = "agent-self-improvement-alerts"
ALERT_STATE_ID = "state"
ADMIN_URL = "https://admin.completeautomate.com/agents?tab=self-improvement"
DIGEST_STALE_HOURS = 30.0
HISTORY_DAYS = 14
MAX_SUMMARY_OUTCOMES = 200
POSITIVE_SIGNALS = frozenset({"accepted", "correct", "suggestion_verified"})
NEGATIVE_SIGNALS = frozenset({"rejected", "incorrect", "suggestion_not_landed"})

logger = logging.getLogger(__name__)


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
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _field(item: object, name: str, default=None):
    if isinstance(item, dict):
        return item.get(name, default)
    return getattr(item, name, default)


def _strip(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def acceptance_rate(outcomes: list) -> dict:
    """Compute acceptance rate and verdict counts for a list of outcomes."""
    accepted = 0
    rejected = 0
    for outcome in outcomes:
        signal = _strip(_field(outcome, "signal")).lower()
        if signal in POSITIVE_SIGNALS:
            accepted += 1
        elif signal in NEGATIVE_SIGNALS:
            rejected += 1
    total = accepted + rejected
    rate = round(accepted / total, 4) if total else None
    return {
        "acceptance_rate": rate,
        "accepted": accepted,
        "rejected": rejected,
        "feedback_total": total,
    }


def acceptance_history(outcomes: list, *, days: int = HISTORY_DAYS) -> list[dict]:
    """Group feedback verdicts by UTC day for the most recent N observed days."""
    buckets: dict[str, dict] = defaultdict(lambda: {"accepted": 0, "rejected": 0})
    for outcome in outcomes:
        signal = _strip(_field(outcome, "signal")).lower()
        if signal not in POSITIVE_SIGNALS and signal not in NEGATIVE_SIGNALS:
            continue
        timestamp = _parse_iso(_field(outcome, "timestamp"))
        if timestamp is None:
            continue
        day = timestamp.date().isoformat()
        if signal in POSITIVE_SIGNALS:
            buckets[day]["accepted"] += 1
        else:
            buckets[day]["rejected"] += 1
    history = []
    for day in sorted(buckets)[-days:]:
        accepted = buckets[day]["accepted"]
        rejected = buckets[day]["rejected"]
        total = accepted + rejected
        history.append(
            {
                "date": day,
                "accepted": accepted,
                "rejected": rejected,
                "feedback_total": total,
                "acceptance_rate": round(accepted / total, 4) if total else None,
            }
        )
    return history


async def record_digest_run(
    agent_id: str,
    status: str,
    *,
    changed: bool = False,
    error: str | None = None,
    now: datetime | None = None,
) -> dict | None:
    """Persist and publish one digest run result; fail-soft on store errors."""
    key = _strip(agent_id)
    run_status = _strip(status).lower()
    if not key:
        raise ValueError("agent_id is required")
    if run_status not in ("success", "failed"):
        raise ValueError("status must be success or failed")
    current = _now(now)
    run_at = _iso(current)
    prior: dict = {}
    try:
        existing = await get_item(DIGEST_STATE_APP, key)
        if isinstance(existing, dict):
            prior = {
                field: value
                for field, value in existing.items()
                if field not in {"app", "id"}
            }
        try:
            runs = int(prior.get("runs") or 0)
        except (TypeError, ValueError):
            runs = 0
        record = {
            **prior,
            "agent_id": key,
            "last_run_at": run_at,
            "last_status": run_status,
            "last_error": _strip(error),
            "last_changed": bool(changed),
            "runs": runs + 1,
        }
        if run_status == "success":
            record["last_success_at"] = run_at
            record["last_success_changed"] = bool(changed)
        await put_item(DIGEST_STATE_APP, key, **record)
    except Exception as exc:  # noqa: BLE001 — state/metrics must not break digests
        logger.warning("could not record digest run for %s: %s", key, exc)
        record = {
            "agent_id": key,
            "last_run_at": run_at,
            "last_status": run_status,
            "last_error": _strip(error),
            "runs": 1,
        }
        if run_status == "success":
            record["last_success_at"] = run_at
    observe_digest_run(
        key,
        run_status,
        success_timestamp=current.timestamp() if run_status == "success" else None,
    )
    return record


async def record_digest_job_run(
    status: str,
    *,
    processed: int = 0,
    changed: int = 0,
    error: str | None = None,
    now: datetime | None = None,
) -> dict | None:
    """Record a run of the scheduled multi-agent digest job."""
    return await record_digest_run(
        DIGEST_JOB_AGENT,
        status,
        changed=changed > 0,
        error=error,
        now=now,
    )


def _lesson_counts(doc: object, agent_id: str) -> dict:
    lessons = _coerce_lessons(doc, agent_id)
    active = sum(1 for lesson in lessons if lesson["status"] == STATUS_ACTIVE)
    retired = sum(1 for lesson in lessons if lesson["status"] == STATUS_RETIRED)
    return {
        "lesson_count": active,
        "retired_lesson_count": retired,
        "total_lessons": len(lessons),
        "lesson_cap": MAX_LESSONS,
        "lesson_set_over_cap": (active > MAX_LESSONS or len(lessons) > MAX_LESSONS),
    }


async def _read_lessons_doc(agent_id: str) -> object:
    try:
        return await get_item(AGENT_LESSONS_APP, agent_id)
    except Exception as exc:  # noqa: BLE001 — summary fails soft per agent
        logger.warning("could not read agent lessons for %s: %s", agent_id, exc)
        return None


async def _read_digest_state(agent_id: str) -> dict:
    try:
        item = await get_item(DIGEST_STATE_APP, agent_id)
    except Exception as exc:  # noqa: BLE001 — summary fails soft per agent
        logger.warning("could not read digest state for %s: %s", agent_id, exc)
        return {}
    return item if isinstance(item, dict) else {}


async def _discover_agents() -> set[str]:
    discovered: set[str] = set()
    try:
        docs = await query_items(DIGEST_STATE_APP, strict=True)
        for doc in docs or []:
            if not isinstance(doc, dict):
                continue
            agent_id = _strip(doc.get("agent_id")) or _strip(doc.get("id"))
            if agent_id and agent_id != DIGEST_JOB_AGENT:
                discovered.add(agent_id)
    except Exception as exc:  # noqa: BLE001 — discovery is best effort
        logger.debug("agent discovery from digest state failed: %s", exc)
    try:
        docs = await query_items(AGENT_LESSONS_APP, strict=True)
        for doc in docs or []:
            if not isinstance(doc, dict):
                continue
            doc_id = _strip(doc.get("id"))
            agent_id = _strip(doc.get("agent_id")) or doc_id
            if (
                agent_id
                and agent_id != SCOPE_SHARED
                and not doc_id.startswith("profile:")
                and doc_id != SCOPE_SHARED
            ):
                discovered.add(agent_id)
    except Exception as exc:  # noqa: BLE001 — discovery is best effort
        logger.debug("agent discovery from lessons failed: %s", exc)
    try:
        outcomes = await list_outcomes(limit=MAX_SUMMARY_OUTCOMES)
        for outcome in outcomes:
            agent_id = _strip(_field(outcome, "agent_id"))
            if agent_id:
                discovered.add(agent_id)
    except Exception as exc:  # noqa: BLE001 — discovery is best effort
        logger.debug("agent discovery from outcomes failed: %s", exc)
    return discovered


def _digest_state_fields(state: dict, now: datetime) -> dict:
    last_run = _parse_iso(state.get("last_run_at"))
    last_success = _parse_iso(state.get("last_success_at"))
    stale_limit = timedelta(hours=DIGEST_STALE_HOURS)
    success = bool(state and _strip(state.get("last_status")) == "success")
    stale = (
        last_success is None or (now - last_success) > stale_limit if state else True
    )
    return {
        "digest_success": success,
        "digest_last_status": _strip(state.get("last_status")) or "never",
        "digest_last_run_at": _strip(state.get("last_run_at")) or None,
        "digest_last_success_at": _strip(state.get("last_success_at")) or None,
        "digest_last_error": _strip(state.get("last_error")),
        "digest_stale": stale,
        "_last_success": last_success,
        "_last_run": last_run,
    }


async def build_agent_summary(
    agents: list[str] | None = None, *, now: datetime | None = None
) -> dict:
    """Build the per-agent acceptance/lessons/digest summary and emit gauges."""
    current = _now(now)
    errors: list[str] = []
    try:
        outcomes = list(await list_outcomes(limit=MAX_SUMMARY_OUTCOMES))
    except Exception as exc:  # noqa: BLE001 — summary fails soft
        logger.warning("could not load outcomes for self-improvement summary: %s", exc)
        outcomes = []
        errors.append("outcomes unavailable")

    by_agent: dict[str, list] = defaultdict(list)
    for outcome in outcomes:
        agent_id = _strip(_field(outcome, "agent_id"))
        if agent_id:
            by_agent[agent_id].append(outcome)

    names = {agent_id for agent_id in by_agent if agent_id}
    for value in agents or []:
        key = _strip(value)
        if key:
            names.add(key)
    names.update(await _discover_agents())

    summaries = []
    for key in sorted(names):
        agent_outcomes = by_agent.get(key, [])
        rate = acceptance_rate(agent_outcomes)
        lesson_doc = await _read_lessons_doc(key)
        lessons = _lesson_counts(lesson_doc, key)
        digest_state = await _read_digest_state(key)
        digest = _digest_state_fields(digest_state, current)
        last_success = digest.pop("_last_success")
        digest.pop("_last_run", None)
        observe_agent_state(
            key,
            acceptance_rate=rate["acceptance_rate"],
            active_lessons=lessons["lesson_count"],
            retired_lessons=lessons["retired_lesson_count"],
            lesson_cap=lessons["lesson_cap"],
            last_success_timestamp=last_success.timestamp() if last_success else None,
            digest_success=digest["digest_success"],
        )
        summaries.append(
            {
                "agent_id": key,
                **rate,
                "total_outcomes": len(agent_outcomes),
                "history": acceptance_history(agent_outcomes, days=HISTORY_DAYS),
                **lessons,
                **digest,
            }
        )

    job_state = await _read_digest_state(DIGEST_JOB_AGENT)
    job_last_run = _parse_iso(job_state.get("last_run_at"))
    job_last_success = _parse_iso(job_state.get("last_success_at"))
    job_stale = job_last_run is None or (current - job_last_run) > timedelta(
        hours=DIGEST_STALE_HOURS
    )
    digest_job = {
        "last_run_at": _strip(job_state.get("last_run_at")) or None,
        "last_status": _strip(job_state.get("last_status")) or "never",
        "last_success_at": _strip(job_state.get("last_success_at")) or None,
        "last_error": _strip(job_state.get("last_error")),
        "last_run": job_last_run.isoformat() if job_last_run else None,
        "last_success": job_last_success.isoformat() if job_last_success else None,
        "stale": job_stale,
        "stale_hours": DIGEST_STALE_HOURS,
    }

    summary = {
        "generated_at": _iso(current),
        "history_days": HISTORY_DAYS,
        "lesson_cap": MAX_LESSONS,
        "agent_count": len(summaries),
        "agents": summaries,
        "digest_job": {
            key: value
            for key, value in digest_job.items()
            if key not in {"last_run", "last_success"}
        },
        "errors": errors,
    }
    summary["alerts"] = evaluate_alerts(summary, now=current)
    return summary


def evaluate_alerts(summary: dict, *, now: datetime | None = None) -> list[dict]:
    """Evaluate digest staleness/failure and lesson-set cap alerts."""
    current = _now(now)
    stale_delta = timedelta(hours=DIGEST_STALE_HOURS)
    alerts: list[dict] = []
    job = summary.get("digest_job") or {}
    last_run = _parse_iso(job.get("last_run_at"))
    if last_run is None:
        alerts.append(
            {
                "kind": "digest_stopped",
                "agent_id": DIGEST_JOB_AGENT,
                "severity": "warning",
                "message": "Agent lessons digest job has not run yet",
                "value": None,
                "limit": DIGEST_STALE_HOURS,
            }
        )
    elif (current - last_run) > stale_delta:
        hours = round((current - last_run).total_seconds() / 3600, 1)
        alerts.append(
            {
                "kind": "digest_stopped",
                "agent_id": DIGEST_JOB_AGENT,
                "severity": "warning",
                "message": (
                    f"Agent lessons digest job has not run for {hours}h "
                    f"(threshold {DIGEST_STALE_HOURS:g}h)"
                ),
                "value": hours,
                "limit": DIGEST_STALE_HOURS,
            }
        )
    if _strip(job.get("last_status")) == "failed":
        alerts.append(
            {
                "kind": "digest_failed",
                "agent_id": DIGEST_JOB_AGENT,
                "severity": "warning",
                "message": (
                    "Agent lessons digest job last run failed"
                    + (
                        f": {_strip(job.get('last_error'))}"
                        if _strip(job.get("last_error"))
                        else ""
                    )
                ),
                "value": 1,
                "limit": 0,
            }
        )
    for agent in summary.get("agents") or []:
        agent_id = _strip(agent.get("agent_id"))
        if not agent_id:
            continue
        last_success = _parse_iso(agent.get("digest_last_success_at"))
        if agent.get("digest_last_status") == "failed":
            alerts.append(
                {
                    "kind": "agent_digest_failed",
                    "agent_id": agent_id,
                    "severity": "warning",
                    "message": (
                        f"Agent lessons digest failed for {agent_id}"
                        + (
                            f": {_strip(agent.get('digest_last_error'))}"
                            if _strip(agent.get("digest_last_error"))
                            else ""
                        )
                    ),
                    "value": 1,
                    "limit": 0,
                }
            )
        if last_success is not None and (current - last_success) > stale_delta:
            hours = round((current - last_success).total_seconds() / 3600, 1)
            alerts.append(
                {
                    "kind": "agent_digest_stopped",
                    "agent_id": agent_id,
                    "severity": "warning",
                    "message": (
                        f"Agent lessons digest for {agent_id} last succeeded "
                        f"{hours}h ago"
                    ),
                    "value": hours,
                    "limit": DIGEST_STALE_HOURS,
                }
            )
        if agent.get("lesson_set_over_cap"):
            count = agent.get("total_lessons", agent.get("lesson_count", 0))
            cap = agent.get("lesson_cap", MAX_LESSONS)
            alerts.append(
                {
                    "kind": "lesson_set_over_cap",
                    "agent_id": agent_id,
                    "severity": "critical",
                    "message": (
                        f"Lesson set for {agent_id} has {count} lessons " f"(cap {cap})"
                    ),
                    "value": count,
                    "limit": cap,
                }
            )
    return alerts


def _alert_key(alert: dict) -> str:
    return f"{alert.get('kind')}:{alert.get('agent_id')}"


async def check_agent_self_improvement_and_notify(
    *, now: datetime | None = None
) -> dict:
    """Evaluate alerts, push newly actionable ones, and persist alert state."""
    checked_at = _iso(_now(now))
    try:
        summary = await build_agent_summary(now=now)
        alerts = summary.get("alerts") or []
        current_keys = sorted({_alert_key(alert) for alert in alerts})
        previous_keys: list[str] = []
        try:
            state = await get_item(ALERT_STATE_APP, ALERT_STATE_ID)
            if isinstance(state, dict) and isinstance(state.get("active"), list):
                previous_keys = [str(key) for key in state["active"]]
        except Exception as exc:  # noqa: BLE001 — state read is best effort
            logger.warning("could not read self-improvement alert state: %s", exc)
        previous = set(previous_keys)
        new_alerts = [alert for alert in alerts if _alert_key(alert) not in previous]
        pushed = 0
        for alert in new_alerts:
            try:
                await send_notification(
                    f"⚠️ Agent self-improvement: {alert.get('kind')}",
                    f"{alert.get('message')} ({alert.get('agent_id')})",
                    ADMIN_URL,
                )
                pushed += 1
            except Exception as exc:  # noqa: BLE001 — alert push is fail-soft
                logger.warning("self-improvement alert push failed: %s", exc)
        try:
            await put_item(
                ALERT_STATE_APP,
                ALERT_STATE_ID,
                active=current_keys,
                updated_at=checked_at,
            )
        except Exception as exc:  # noqa: BLE001 — state write is fail-soft
            logger.warning("could not persist self-improvement alert state: %s", exc)
        return {
            "alerts": alerts,
            "new": [
                {"kind": alert.get("kind"), "agent_id": alert.get("agent_id")}
                for alert in new_alerts
            ],
            "recovered": sorted(previous - set(current_keys)),
            "pushed": pushed,
            "checked_at": checked_at,
        }
    except Exception as exc:  # noqa: BLE001 — alert checks never crash callers
        logger.warning("agent self-improvement alert check failed: %s", exc)
        return {"error": str(exc), "checked_at": checked_at}


get_agent_self_improvement_summary = build_agent_summary
check_self_improvement_alerts = check_agent_self_improvement_and_notify
