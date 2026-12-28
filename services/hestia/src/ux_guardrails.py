"""Profile-scoped UX guardrails, metrics, and review audit trail."""

import asyncio
import logging
from collections import Counter as Tally
from datetime import datetime, timezone
from uuid import uuid4

import agent_lessons
import agent_outcomes
import po_status
import push
import scope_profiles
import screenshot_client
from clio_client import get_item_strict, put_item, query_items
from fail_soft import fail_soft, fail_soft_call
from prometheus_client import Counter, Gauge

from shared.profiles import STORY_PROFILES

logger = logging.getLogger(__name__)
UX_AGENT_ID = "ux-designer"
UX_GUARDRAILS_STATE_APP = "ux-guardrails-state"
UX_GUARDRAILS_ALERTS_APP = "ux-guardrails-alerts"
UX_REVIEW_AUDIT_APP = "ux-review-audit"
REVIEW_AUDIT_APP = UX_REVIEW_AUDIT_APP
STATE_ID = "state"
AUDIT_TIMEOUT = 0.5
VERIFICATION_SIGNALS = {
    f"suggestion_{verdict}": verdict
    for verdict in ("verified", "not_landed", "inconclusive")
}

BOUNDARY_FIELDS = frozenset(
    {
        "priority",
        "story",
        "story_id",
        "create_story",
        "code",
        "patch",
        "files",
        "affected_files",
        "implementation",
        "implementation_approach",
        "effort",
        "estimate",
        "risk",
    }
)
_UX_OUTPUT_FIELDS = frozenset(
    {"title", "description", "severity", "component", "standard"}
)

SCREENS_COVERED = Gauge(
    "hestia_ux_screens_covered_total", "Screens with a capture", ["profile", "viewport"]
)
SCREENS_TOTAL = Gauge(
    "hestia_ux_screens_total_total", "Screens expected", ["profile", "viewport"]
)
SCREENS_COVERED_SNAPSHOT = Gauge(
    "hestia_ux_screens_covered",
    "Screens with a capture (snapshot)",
    ["profile", "viewport"],
)
SCREENS_TOTAL_SNAPSHOT = Gauge(
    "hestia_ux_screens_total", "Screens expected (snapshot)", ["profile", "viewport"]
)
COVERAGE_PCT = Gauge("hestia_ux_coverage_pct", "Viewport coverage percent", ["profile"])
SUGGESTIONS = Gauge(
    "hestia_ux_suggestions", "Stored UX suggestions by status", ["profile", "status"]
)
SUGGESTION_DECISIONS = Counter(
    "hestia_ux_suggestion_decisions_total", "New PO decisions", ["profile", "status"]
)
ACCEPTANCE_RATE = Gauge(
    "hestia_ux_suggestion_acceptance_rate",
    "Accepted fraction of decided suggestions",
    ["profile"],
)
LESSONS_INJECTED = Counter(
    "hestia_ux_lessons_injected_total", "UX lessons injected into prompts", ["profile"]
)
LESSON_KILL_SWITCH = Gauge(
    "hestia_ux_lesson_kill_switch", "Any applicable lesson scope disabled", ["profile"]
)
LESSON_KILL_SWITCH_DISABLED = Gauge(
    "hestia_ux_lesson_kill_switch_disabled",
    "1 when any applicable lesson scope is disabled for the profile",
    ["profile"],
)
NOT_LANDED = Counter(
    "hestia_ux_suggestion_not_landed_total", "New not-landed verdicts", ["profile"]
)


def enforce_ux_boundary(suggestion: dict) -> dict:
    """Keep only model-owned fields, before adding server-owned metadata."""
    return {key: value for key, value in suggestion.items() if key in _UX_OUTPUT_FIELDS}


validate_ux_boundary = enforce_ux_boundary


def observe_ux_lessons_injected(profile: str, count: int = 1) -> None:
    LESSONS_INJECTED.labels(profile).inc(count)


def observe_ux_suggestion_decision(profile: str, status: str) -> None:
    if status not in (po_status.STATUS_ACCEPTED, po_status.STATUS_DISMISSED):
        raise ValueError(f"invalid UX suggestion decision: {status}")
    SUGGESTION_DECISIONS.labels(profile, status).inc()


def observe_not_landed(profile: str) -> None:
    NOT_LANDED.labels(profile).inc()


def _iso(now: datetime | None) -> str:
    now = now or datetime.now(timezone.utc)
    return (
        now.replace(tzinfo=now.tzinfo or timezone.utc)
        .astimezone(timezone.utc)
        .isoformat()
    )


@fail_soft(level=logging.WARNING)
async def record_ux_review_audit(
    profile: str,
    screen: str = "",
    viewport: str = "",
    suggestion_ids: list[str] | None = None,
    lessons_used: list[str] | None = None,
    review_id: str = "",
    screenshot_id: str = "",
    action: str = "",
    decision: str = "",
    story_id: str = "",
    now: datetime | None = None,
) -> dict | None:
    audit_id = uuid4().hex
    fields = {
        "recorded_at": _iso(now),
        "profile": profile,
        "screen": screen,
        "viewport": viewport,
        "suggestion_ids": suggestion_ids or [],
        "lessons_used": lessons_used or [],
        "lesson_count": len(lessons_used or []),
        "review_id": review_id,
        "screenshot_id": screenshot_id,
        "action": action,
        "decision": decision,
        "story_id": story_id,
    }
    await asyncio.wait_for(
        put_item(UX_REVIEW_AUDIT_APP, audit_id, **fields), AUDIT_TIMEOUT
    )
    
    # Record outcome for UX-designer agent (COM-28)
    try:
        from agent_outcomes import record_outcome
        await record_outcome(
            agent_id="ux-designer",
            source=f"ux-review-{audit_id}",
            signal="review-audit",
            timestamp=fields["recorded_at"],
            evidence=f"UX review audit recorded for profile {profile}: screen={screen}, viewport={viewport}, action={action}, decision={decision}",
            evidence_url=None,
            details={"profile": profile, "screen": screen, "viewport": viewport, "action": action, "decision": decision, "suggestion_count": len(suggestion_ids or [])},
        )
    except Exception as exc:  # noqa: BLE001 — outcome recording fails soft
        logger.warning("Failed to record UX-designer review outcome: %s", exc)
    
    return {"id": audit_id, **fields}


@fail_soft(default=list, level=logging.WARNING)
async def list_ux_review_audits(
    profile: str | None = None, limit: int = 50
) -> list[dict]:
    items = await query_items(UX_REVIEW_AUDIT_APP)
    return sorted(
        (item for item in items if profile is None or item.get("profile") == profile),
        key=lambda item: item.get("recorded_at") or "",
        reverse=True,
    )[:limit]


def _coverage(report: dict | None) -> dict:
    report = report or {}
    covered = dict(report.get("captured_by_viewport") or {})
    missing = dict(report.get("missing_by_viewport") or {})
    shelves = [item for item in (report.get("screens") or []) if isinstance(item, dict)]
    viewports = list(
        dict.fromkeys(
            [
                *(report.get("viewport_names") or []),
                *covered,
                *missing,
                *(report.get("total_by_viewport") or {}),
                *(
                    vp
                    for screen in shelves
                    for vp in (
                        (screen.get("viewports") or {}).keys()
                        if isinstance(screen.get("viewports"), dict)
                        else screen.get("missing_viewports") or []
                    )
                ),
            ]
        )
    )
    screens_covered = {}
    screens_total = {}
    totals_by_viewport = report.get("total_by_viewport") or {}
    for name in viewports:
        if name in covered:
            count = covered.get(name, 0)
        elif report.get("screens_covered_by_viewport"):
            count = (report.get("screens_covered_by_viewport") or {}).get(name, 0)
        else:
            count = sum(
                1
                for screen in shelves
                if isinstance(screen.get("viewports"), dict)
                and bool(screen["viewports"].get(name))
                or isinstance(screen.get("captures"), dict)
                and bool(screen["captures"].get(name))
            )
        screens_covered[name] = int(count or 0)
        if name in totals_by_viewport:
            total = totals_by_viewport.get(name, 0)
        elif shelves:
            total = sum(
                1
                for screen in shelves
                if isinstance(screen.get("viewports"), dict)
                and name in screen["viewports"]
                or isinstance(screen.get("captures"), dict)
                and name in screen["captures"]
            )
        else:
            total = report.get("total_screens", 0)
        screens_total[name] = int(total or 0)
    return {
        "coverage_pct": report.get("coverage_pct"),
        "screens_covered": screens_covered,
        "screens_total": screens_total,
        "missing_by_viewport": missing,
    }


def _kill_switch(profile: str, config: dict | None) -> dict:
    if config is None:
        return {
            "disabled": False,
            "profile": False,
            "role": False,
            "shared": False,
            "global": False,
            "scopes": {},
        }
    scopes = config.get("scopes") or {}
    profile_key, role_key = f"profile:{profile}", f"role:{UX_AGENT_ID}"
    flags = {
        "profile": profile in config.get("profiles", [])
        or bool(scopes.get(profile_key)),
        "role": UX_AGENT_ID in config.get("roles", []) or bool(scopes.get(role_key)),
        "shared": bool(config.get("shared") or scopes.get("shared")),
        "global": bool(config.get("global")),
    }
    return {
        "disabled": any(flags.values()),
        **flags,
        "scopes": {
            key: True
            for scope, key in (
                ("profile", profile_key),
                ("role", role_key),
                ("shared", "shared"),
            )
            if flags[scope]
        },
    }


def _previous_coverage(previous: dict | None) -> dict:
    previous = previous or {}
    entries = previous.get("profiles", previous.get("coverage", previous))
    if isinstance(entries, list):
        entries = {item["profile"]: item for item in entries}
    values = {}
    for profile, value in entries.items():
        if isinstance(value, dict):
            value = value.get("coverage", value)
        if isinstance(value, dict):
            value = value.get("coverage_pct")
        if isinstance(value, (int, float)):
            values[profile] = value
    return values


def _coverage_drop(profile: str, current: float, previous: float) -> dict:
    return {
        "kind": "coverage_drop",
        "severity": "warning",
        "profile": profile,
        "message": f"{profile} UX coverage dropped from {previous:g}% to {current:g}%",
        "previous_pct": previous,
        "current_pct": current,
        "delta": current - previous,
        "value": current,
        "limit": previous,
    }


def evaluate_ux_alerts(
    summary: dict, previous: dict | None = None, now: datetime | None = None
) -> list[dict]:
    prior = _previous_coverage(previous)
    alerts = {}
    for item in summary["profiles"]:
        profile = item["profile"]
        pct = item["coverage"]["coverage_pct"]
        if profile in prior and pct is not None and pct < prior[profile]:
            alert = _coverage_drop(profile, pct, prior[profile])
            alerts[_alert_key(alert)] = alert
        for suggestion in item.get("not_landed_suggestions", []):
            suggestion_id = suggestion["suggestion_id"]
            alert = {
                "kind": "suggestion_not_landed",
                "severity": "warning",
                "profile": profile,
                **suggestion,
                "message": f"{profile} UX suggestion {suggestion_id} did not land",
                "value": 1,
                "limit": 0,
            }
            alerts[_alert_key(alert)] = alert
    return list(alerts.values())


def _suggestion_summary(
    profile: str, suggestions: list[dict], outcomes: list[dict]
) -> tuple[dict, list[dict]]:
    items = {item["id"]: item for item in suggestions if item.get("profile") == profile}
    counts = Tally(item["status"] for item in items.values())
    evidence = {}
    for outcome in outcomes:
        details = outcome.get("details") or {}
        owner = outcome.get("profile") or details.get("profile")
        suggestion_id = details.get("suggestion_id") or outcome.get("source")
        if (
            owner == profile
            and suggestion_id
            and outcome.get("signal") in VERIFICATION_SIGNALS
        ):
            evidence.setdefault(
                suggestion_id,
                (VERIFICATION_SIGNALS[outcome["signal"]], details, outcome),
            )

    verdicts = Tally()
    not_landed = []
    for suggestion_id in items.keys() | evidence.keys():
        item = items.get(suggestion_id, {})
        signal, details, outcome = evidence.get(suggestion_id, ("", {}, {}))
        verdict = item.get("verification_status") or signal
        verdicts[verdict] += 1
        if verdict == "not_landed":
            not_landed.append(
                {
                    "suggestion_id": suggestion_id,
                    "screen": item.get("screen") or details.get("screen") or "",
                    "viewport": item.get("viewport") or details.get("viewport") or "",
                    "story_id": item.get("verification_story_id")
                    or item.get("created_identifier")
                    or details.get("story_id")
                    or outcome.get("story_id")
                    or "",
                }
            )
    decided = counts["accepted"] + counts["dismissed"]
    return {
        "accepted": counts["accepted"],
        "dismissed": counts["dismissed"],
        "open": counts["open"],
        "total": len(items),
        "acceptance_rate": counts["accepted"] / decided if decided else None,
        **{key: verdicts[key] for key in VERIFICATION_SIGNALS.values()},
    }, sorted(not_landed, key=lambda item: item["suggestion_id"])


def _emit_metrics(item: dict, suggestions_available: bool) -> None:
    profile = item["profile"]
    coverage, suggestions = item["coverage"], item["suggestions"]
    unknown = float("nan")
    for viewport, count in coverage["screens_total"].items():
        SCREENS_TOTAL.labels(profile, viewport).set(count)
        SCREENS_TOTAL_SNAPSHOT.labels(profile, viewport).set(count)
        covered_count = coverage["screens_covered"].get(viewport, 0)
        SCREENS_COVERED.labels(profile, viewport).set(covered_count)
        SCREENS_COVERED_SNAPSHOT.labels(profile, viewport).set(covered_count)
    pct = coverage["coverage_pct"]
    COVERAGE_PCT.labels(profile).set(pct if pct is not None else unknown)
    for status in ("accepted", "dismissed", "open"):
        SUGGESTIONS.labels(profile, status).set(
            suggestions[status] if suggestions_available else unknown
        )
    rate = suggestions["acceptance_rate"]
    ACCEPTANCE_RATE.labels(profile).set(rate if rate is not None else unknown)
    disabled = item["kill_switch"]["disabled"]
    LESSON_KILL_SWITCH.labels(profile).set(
        disabled if disabled is not None else unknown
    )
    LESSON_KILL_SWITCH_DISABLED.labels(profile).set(1 if disabled else 0)


@fail_soft(level=logging.WARNING)
async def _read_state(app: str) -> dict | None:
    return await get_item_strict(app, STATE_ID) or {}


async def build_ux_summary(
    profiles: list[str] | None = None,
    now: datetime | None = None,
    previous: dict | None = None,
) -> dict:
    captured_at = _iso(now)
    if profiles is None:
        configured = await fail_soft_call(
            scope_profiles.list_profiles, default=[], level=logging.WARNING
        )
        profiles = [item["name"] for item in configured if item.get("name")] or list(
            STORY_PROFILES
        )
    profiles = list(dict.fromkeys(profiles))
    state, suggestions, outcomes, config, *reports = await asyncio.gather(
        _read_state(UX_GUARDRAILS_STATE_APP),
        fail_soft_call(po_status.list_suggestions, status=None, level=logging.WARNING),
        fail_soft_call(
            agent_outcomes.list_outcomes,
            agent_id=UX_AGENT_ID,
            limit=200,
            level=logging.WARNING,
        ),
        fail_soft_call(agent_lessons.get_lesson_kill_switch, level=logging.WARNING),
        *(
            fail_soft_call(
                screenshot_client.get_viewport_coverage, profile, level=logging.WARNING
            )
            for profile in profiles
        ),
    )
    outcome_items = [_outcome_row(item) for item in outcomes or []]
    entries = []
    for profile, report in zip(profiles, reports):
        counts, not_landed = _suggestion_summary(
            profile, suggestions or [], outcome_items
        )
        lessons_injected = LESSONS_INJECTED.labels(profile)._value.get()
        item = {
            "profile": profile,
            "coverage": _coverage(report),
            "suggestions": counts,
            "not_landed_suggestions": not_landed,
            "lessons_injected": lessons_injected,
            "kill_switch": _kill_switch(profile, config),
        }
        item.update(
            {
                "coverage_pct": item["coverage"]["coverage_pct"],
                "screens_covered": item["coverage"]["screens_covered"],
                "screens_total": item["coverage"]["screens_total"],
                **{
                    field: counts[field]
                    for field in (
                        "accepted",
                        "dismissed",
                        "open",
                        "total",
                        "acceptance_rate",
                        "verified",
                        "not_landed",
                        "inconclusive",
                    )
                },
                "kill_switch_disabled": item["kill_switch"]["disabled"],
            }
        )
        _emit_metrics(item, suggestions is not None)
        entries.append(item)

    summary = {"profiles": entries, "checked_at": captured_at}
    alerts = evaluate_ux_alerts(summary, previous if previous is not None else state)
    coverage = _previous_coverage(state)
    baselines = dict((state or {}).get("coverage_alert_baselines") or {})
    # A dashboard read must not consume a coverage drop before the checker sees it.
    for alert in alerts:
        if alert["kind"] == "coverage_drop":
            baselines.setdefault(alert["profile"], alert["previous_pct"])
    new_drops = {
        alert["profile"] for alert in alerts if alert["kind"] == "coverage_drop"
    }
    for item in entries:
        profile, pct = item["profile"], item["coverage"]["coverage_pct"]
        if pct is not None:
            coverage[profile] = pct
            baseline = baselines.get(profile)
            if baseline is not None and isinstance(baseline, (int, float)):
                if pct >= baseline:
                    baselines.pop(profile)
                elif previous is None and profile not in new_drops:
                    alerts.append(_coverage_drop(profile, pct, float(baseline)))
        item["alerts"] = [alert for alert in alerts if alert["profile"] == profile]

    if state is not None:
        await fail_soft_call(
            put_item,
            UX_GUARDRAILS_STATE_APP,
            STATE_ID,
            coverage=coverage,
            coverage_alert_baselines=baselines,
            active=sorted(_alert_key(alert) for alert in alerts),
            updated_at=captured_at,
            level=logging.WARNING,
        )
    summary["alerts"] = alerts
    summary["suggestion_data_available"] = (
        suggestions is not None and outcomes is not None
    )
    
    # Record outcome for UX-designer agent (COM-28)
    try:
        from agent_outcomes import record_outcome
        profile_count = len(entries)
        await record_outcome(
            agent_id="ux-designer",
            source="ux-summary",
            signal="summary-built",
            timestamp=captured_at,
            evidence=f"UX summary built for {profile_count} profiles at {captured_at}",
            evidence_url=None,
            details={"profile_count": profile_count, "alerts": len(alerts)},
        )
    except Exception as exc:  # noqa: BLE001 — outcome recording fails soft
        logger.warning("Failed to record UX-designer summary outcome: %s", exc)
    
    return summary


def _outcome_row(item: object) -> dict:
    if isinstance(item, dict):
        return item
    dump = getattr(item, "model_dump", None)
    if callable(dump):
        return dump()
    return {
        field: getattr(item, field, None)
        for field in (
            "id",
            "agent_id",
            "source",
            "signal",
            "story_id",
            "timestamp",
            "evidence",
            "details",
            "profile",
        )
    }


def _alert_key(alert: dict) -> str:
    key = f"{alert['kind']}:{alert['profile']}"
    return f"{key}:{alert['suggestion_id']}" if "suggestion_id" in alert else key


_check_lock = asyncio.Lock()


async def check_ux_guardrails_and_notify(now: datetime | None = None) -> dict:
    async with _check_lock:
        summary, state = await asyncio.gather(
            build_ux_summary(now=now), _read_state(UX_GUARDRAILS_ALERTS_APP)
        )
        alerts = summary["alerts"]
        checked_at = summary["checked_at"]
        previous = set((state or {}).get("active", []))
        active = {_alert_key(alert) for alert in alerts}
        # Missing source data is not evidence that an alert recovered.
        for item in summary["profiles"]:
            if item["coverage"]["coverage_pct"] is None:
                key = f"coverage_drop:{item['profile']}"
                active.update(previous & {key})
        if not summary["suggestion_data_available"]:
            active.update(
                key for key in previous if key.startswith("suggestion_not_landed:")
            )
        new = [alert for alert in alerts if _alert_key(alert) not in previous]
        pushed = 0
        if state is not None:
            for alert in new:
                result = await fail_soft_call(
                    push.send_notification,
                    f"UX guardrails: {alert['kind']}",
                    alert["message"],
                    level=logging.WARNING,
                )
                if (
                    isinstance(result, dict)
                    and result.get("failed")
                    and not result.get("sent")
                ):
                    active.discard(_alert_key(alert))
                else:
                    pushed += 1
            await fail_soft_call(
                put_item,
                UX_GUARDRAILS_ALERTS_APP,
                STATE_ID,
                active=sorted(active),
                updated_at=checked_at,
                level=logging.WARNING,
            )
        return {
            "alerts": alerts,
            "new": new,
            "recovered": sorted(previous - active),
            "pushed": pushed,
            "checked_at": checked_at,
        }


# Friendly aliases for callers/tests using shorter names.
build_ux_metrics = build_ux_summary
get_ux_summary = build_ux_summary
get_ux_guardrail_summary = build_ux_summary
evaluate_alerts = evaluate_ux_alerts
record_review_audit = record_ux_review_audit
record_ux_audit = record_ux_review_audit
list_review_audits = list_ux_review_audits
list_ux_audits = list_ux_review_audits
check_ux_guardrail_alerts = check_ux_guardrails_and_notify
