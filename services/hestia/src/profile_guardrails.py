"""Focus-inheritance and skill-scope guardrails for Hestia agent runs."""

import asyncio
import logging
from collections import defaultdict
from datetime import datetime, timezone
from uuid import uuid4

from prometheus_client import Counter as PromCounter
from prometheus_client import Gauge

import agent_skills
import focus_areas
import scope_profiles
from athena_client import UpstreamError
from clio_client import put_item, query_items
from profile_code_context import profile_code_context
from push import send_notification

logger = logging.getLogger(__name__)

RUN_AUDIT_APP = "agent-run-audit"
AGENT_RUN_AUDIT_APP = RUN_AUDIT_APP
CAPTURE_TIMEOUT = 0.5
ADMIN_URL = "https://admin.completeautomate.com/oracle"
CHAIN = ("profile", "oracle", "product-owner", "code-analyst")
_MISMATCH_REASONS = (
    "profile_mismatch",
    "missing_focus",
    "cross_profile_focus",
    "cross_profile_skill",
)
_LEAK_REASONS = {"profile_mismatch", "cross_profile_focus", "cross_profile_skill"}

RUNS_TOTAL = PromCounter(
    "hestia_agent_runs_total",
    "Agent runs audited per profile and agent",
    ["profile", "agent"],
)
FOCUS_MISMATCHES_TOTAL = PromCounter(
    "hestia_focus_inheritance_mismatches_total",
    "Focus-inheritance mismatches per profile, agent and reason",
    ["profile", "agent", "reason"],
)
SKILLS_INJECTED_TOTAL = PromCounter(
    "hestia_skills_injected_total",
    "Skills inherited per profile, agent and scope",
    ["profile", "agent", "scope"],
)
KILL_SWITCH_STATE = Gauge(
    "hestia_skill_kill_switch_disabled",
    "Skill kill-switch state per scope (1 disabled, 0 enabled)",
    ["scope", "scope_id"],
)
FOCUS_MISSING_GAUGE = Gauge(
    "hestia_profile_focus_missing",
    "Whether a scope profile has no focus set (1 missing)",
    ["profile"],
)
GUARDRAIL_ALERTS = Gauge(
    "hestia_profile_guardrail_alerts",
    "Active profile guardrail alerts per profile and kind",
    ["profile", "kind"],
)


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _profile(value: object) -> str:
    return _text(value).casefold()


def _now(now: datetime | str | None = None) -> str:
    if isinstance(now, str):
        return now
    return (now or datetime.now(timezone.utc)).isoformat()


def _normalize_skills(skills: object) -> list[dict]:
    normalized = []
    entries = skills if isinstance(skills, (list, tuple)) else []
    for skill in entries:
        if not isinstance(skill, dict):
            continue
        normalized.append(
            {
                "id": _text(skill.get("id")),
                "name": _text(skill.get("name")),
                "version": skill.get("version", 1),
                "scope": _text(skill.get("scope")),
                "scope_id": _text(skill.get("scope_id")),
                "profile_id": _text(skill.get("profile_id")),
                "digest": _text(skill.get("digest")),
                "digest_run_id": _text(skill.get("digest_run_id")),
            }
        )
    return normalized


def _focus_map(known_profile_focuses: object) -> dict[str, set[str]]:
    mapping: dict[str, set[str]] = {}
    if not isinstance(known_profile_focuses, dict):
        return mapping
    for profile, focuses in known_profile_focuses.items():
        name = _profile(profile)
        if not name:
            continue
        values = [focuses] if isinstance(focuses, str) else list(focuses or [])
        mapping[name] = {_text(value).casefold() for value in values if _text(value)}
    return mapping


def build_inheritance_chain(
    profile: str,
    *,
    focus: str | None = None,
    focus_feature: str | None = None,
    label: str = "",
    skills_by_agent: dict[str, list] | None = None,
) -> dict:
    """Return the profile -> Oracle -> PO -> Apollo inheritance chain snapshot."""
    name = _profile(profile)
    context = profile_code_context(name, label=label or None)
    profile_label = label or context["label"]
    inherited_focus = _text(focus) or None
    inherited_feature = _text(focus_feature) or None
    skills_by_agent = skills_by_agent if isinstance(skills_by_agent, dict) else {}

    def entry(agent_id: str, parents: list[str]) -> dict:
        return {
            "agent_id": agent_id,
            "profile": name,
            "focus": inherited_focus,
            "focus_feature": inherited_feature,
            "inherited_from": parents,
            "skills": _normalize_skills(skills_by_agent.get(agent_id, [])),
        }

    return {
        "chain": list(CHAIN),
        "profile": {
            "profile": name,
            "label": profile_label,
            "focus": inherited_focus,
            "focus_feature": inherited_feature,
        },
        "oracle": entry("oracle", ["profile"]),
        "product-owner": entry("product-owner", ["profile", "oracle"]),
        "code-analyst": {
            **entry("code-analyst", ["profile", "oracle", "product-owner"]),
            "repos": list(context["repos"]),
            "app_paths": list(context["app_paths"]),
            "conventions": list(context["conventions"]),
        },
    }


def evaluate_run_inheritance(
    profile: str,
    *,
    agent_id: str = "",
    focus: str | None = None,
    actual_profile: str | None = None,
    expected_profile: str | None = None,
    skills: object = (),
    known_profile_focuses: object = None,
) -> dict:
    """Evaluate profile/focus/skill inheritance for one run and flag leakage."""
    name = _profile(profile)
    reasons: list[str] = []
    actual = _profile(actual_profile) or name
    expected = _profile(expected_profile)
    if name and actual and actual != name:
        reasons.append("profile_mismatch")
    if name and expected and expected != name:
        reasons.append("profile_mismatch")
    focus_text = _text(focus)
    if not focus_text:
        reasons.append("missing_focus")
    else:
        mapping = _focus_map(known_profile_focuses)
        own = mapping.get(name, set())
        other = set().union(
            *(focuses for key, focuses in mapping.items() if key != name)
        )
        lowered = focus_text.casefold()
        if lowered in other and lowered not in own:
            reasons.append("cross_profile_focus")
    for skill in _normalize_skills(
        list(skills) if isinstance(skills, (list, tuple)) else []
    ):
        scope = skill["scope"]
        scope_id = _profile(skill["scope_id"]) or _profile(skill["profile_id"])
        skill_profile = _profile(skill["profile_id"])
        if scope in {"profile", "profile_role"}:
            if scope_id and name and scope_id != name:
                reasons.append("cross_profile_skill")
        elif skill_profile and name and skill_profile != name:
            reasons.append("cross_profile_skill")
    ordered = [reason for reason in _MISMATCH_REASONS if reason in reasons]
    return {
        "mismatch": bool(ordered),
        "reasons": ordered,
        "missing_focus": "missing_focus" in ordered,
        "cross_profile_leakage": bool(set(ordered) & _LEAK_REASONS),
    }


def _kill_switch_summary(config: object) -> tuple[dict, dict[str, int]]:
    normalized = agent_skills._normalize_kill_switch(config)
    state = {"global": int(bool(normalized["global"]))}
    for bucket, prefix in (
        ("roles", "role"),
        ("profiles", "profile"),
        ("profile_roles", "profile_role"),
    ):
        for value in normalized.get(bucket, []):
            state[f"{prefix}:{value}"] = 1
    for key, value in (normalized.get("scopes") or {}).items():
        state[key] = int(bool(value))
    summary = {
        "disabled": bool(normalized["disabled"]),
        "global": bool(normalized["global"]),
        "roles": list(normalized.get("roles", [])),
        "profiles": list(normalized.get("profiles", [])),
        "profile_roles": list(normalized.get("profile_roles", [])),
        "reason": normalized.get("reason", ""),
        "state": dict(sorted(state.items())),
    }
    return summary, state


def update_kill_switch_metric(config: object) -> dict:
    summary, state = _kill_switch_summary(config)
    try:
        KILL_SWITCH_STATE.clear()
    except Exception:  # noqa: BLE001 - metric updates must never fail a run
        pass
    for key, value in state.items():
        scope, _, scope_id = key.partition(":")
        KILL_SWITCH_STATE.labels(scope=scope, scope_id=scope_id).set(value)
    return summary


async def _resolve_context(
    profile: str, focus: str | None, focus_feature: str | None = None
) -> dict:
    if profile and focus:
        return {
            "profile": profile,
            "focus": focus,
            "focus_feature": _text(focus_feature) or None,
            "label": "",
        }
    try:
        context = await asyncio.wait_for(
            scope_profiles.get_active_profile_focus(), CAPTURE_TIMEOUT
        )
    except Exception as exc:  # noqa: BLE001 - audit context is best-effort
        logger.warning("guardrails: active profile lookup failed: %s", exc)
        context = {}
    active = _profile(context.get("profile")) if isinstance(context, dict) else ""
    if profile and active and profile != active:
        return {
            "profile": profile,
            "focus": focus,
            "focus_feature": _text(focus_feature) or None,
            "label": "",
        }
    return {
        "profile": profile or active,
        "focus": focus or (context.get("focus") if isinstance(context, dict) else None),
        "focus_feature": (
            _text(focus_feature)
            or (
                _text(context.get("focus_feature")) if isinstance(context, dict) else ""
            )
            or None
        ),
        "label": _text(context.get("label")) if isinstance(context, dict) else "",
    }


async def _resolve_skills(
    agent_id: str, profile: str, digest_run_id: str
) -> dict | None:
    try:
        return await asyncio.wait_for(
            agent_skills.resolve_skills(
                agent_id, profile or None, digest_run_id=digest_run_id or None
            ),
            CAPTURE_TIMEOUT,
        )
    except Exception as exc:  # noqa: BLE001 - skill resolution is best-effort here
        logger.warning("guardrails: skill resolution failed for %s: %s", agent_id, exc)
        return None


async def record_agent_run(
    agent_id: str,
    profile_id: str = "",
    *,
    focus: str | None = None,
    focus_feature: str | None = None,
    focus_source: str = "",
    skills_resolved: dict | None = None,
    skills: list | None = None,
    kill_switch: object = None,
    prompt_snapshot_id: str = "",
    digest_run_id: str = "",
    run_id: str | None = None,
    expected_profile: str | None = None,
    known_profile_focuses: object = None,
    now: datetime | str | None = None,
    persist: bool = True,
) -> dict:
    """Record and evaluate one agent run's inherited profile, focus and skills."""
    agent_id = _text(agent_id)
    if not agent_id:
        raise ValueError("agent_id is required")
    run_id = _text(run_id) or _text(digest_run_id) or uuid4().hex[:12]
    context = await _resolve_context(_profile(profile_id), focus, focus_feature)
    profile = _profile(context["profile"])
    resolved = (
        skills_resolved
        if isinstance(skills_resolved, dict)
        else await _resolve_skills(agent_id, profile, digest_run_id)
    )
    raw_skills = (
        skills
        if skills is not None
        else (resolved.get("skills") if isinstance(resolved, dict) else [])
    )
    normalized_skills = _normalize_skills(raw_skills)
    if kill_switch is None:
        kill_switch = (
            resolved.get("kill_switch") if isinstance(resolved, dict) else None
        )
    disabled_by = resolved.get("disabled_by") if isinstance(resolved, dict) else None
    kill_summary = update_kill_switch_metric(kill_switch)
    kill_doc = {**kill_summary, "disabled_by": disabled_by or ""}
    evaluation = evaluate_run_inheritance(
        profile,
        agent_id=agent_id,
        focus=context["focus"],
        actual_profile=profile,
        expected_profile=expected_profile,
        skills=normalized_skills,
        known_profile_focuses=known_profile_focuses,
    )
    skills_by_scope: dict[str, int] = {}
    for skill in normalized_skills:
        scope = skill["scope"] or "unknown"
        skills_by_scope[scope] = skills_by_scope.get(scope, 0) + 1
    chain = build_inheritance_chain(
        profile,
        focus=context["focus"],
        focus_feature=context["focus_feature"],
        label=context.get("label", ""),
    )
    doc = {
        "id": f"{agent_id}:{run_id}",
        "agent_id": agent_id,
        "profile": profile,
        "agent_profile": profile,
        "focus": context["focus"],
        "focus_feature": context["focus_feature"],
        "focus_source": focus_source or ("profile" if context["focus"] else "none"),
        "inheritance_chain": chain["chain"],
        "skills": normalized_skills,
        "skills_by_scope": dict(sorted(skills_by_scope.items())),
        "skill_count": len(normalized_skills),
        "kill_switch": kill_doc,
        "prompt_snapshot_id": _text(prompt_snapshot_id),
        "digest_run_id": _text(digest_run_id),
        "run_id": run_id,
        "recorded_at": _now(now),
        "mismatch": evaluation["mismatch"],
        "mismatch_reasons": evaluation["reasons"],
        "missing_focus": evaluation["missing_focus"],
        "cross_profile_leakage": evaluation["cross_profile_leakage"],
        "expected_profile": _profile(expected_profile),
    }
    metric_profile = profile or "unknown"
    RUNS_TOTAL.labels(profile=metric_profile, agent=agent_id).inc()
    for reason in evaluation["reasons"]:
        FOCUS_MISMATCHES_TOTAL.labels(
            profile=metric_profile, agent=agent_id, reason=reason
        ).inc()
    for scope, count in skills_by_scope.items():
        SKILLS_INJECTED_TOTAL.labels(
            profile=metric_profile, agent=agent_id, scope=scope
        ).inc(count)
    recorded = False
    if persist:
        try:
            await put_item(RUN_AUDIT_APP, doc["id"], **doc)
            recorded = True
        except (
            Exception
        ) as exc:  # noqa: BLE001 - guardrail telemetry never breaks agents
            logger.warning(
                "guardrails: failed to record %s audit for %s: %s",
                agent_id,
                profile or "unknown",
                exc,
            )
    return {**doc, "recorded": recorded}


record_run_audit = record_agent_run


async def capture_agent_run(
    agent_id: str, profile_id: str = "", **kwargs
) -> dict | None:
    """Bounded fail-soft wrapper used by agent hooks."""
    try:
        return await asyncio.wait_for(
            record_agent_run(agent_id, profile_id, **kwargs), CAPTURE_TIMEOUT
        )
    except Exception as exc:  # noqa: BLE001 - hooks must never fail an agent run
        logger.warning(
            "guardrails: could not capture %s run for %s: %s",
            agent_id,
            profile_id or "unknown",
            exc,
        )
        return None


capture_run_audit = capture_agent_run


async def list_run_audits(
    *,
    agent_id: str | None = None,
    profile_id: str | None = None,
    mismatch: bool | None = None,
    limit: int = 100,
) -> list[dict]:
    if not 1 <= limit <= 200:
        raise ValueError("limit must be between 1 and 200")
    try:
        rows = await query_items(RUN_AUDIT_APP, strict=True)
    except Exception as exc:  # noqa: BLE001 - surface as upstream failure
        raise UpstreamError(f"could not read agent run audit: {exc}") from exc
    agent = _text(agent_id).casefold()
    profile = _profile(profile_id)
    items = [
        row
        for row in rows
        if isinstance(row, dict)
        and (not agent or _text(row.get("agent_id")).casefold() == agent)
        and (not profile or _profile(row.get("profile")) == profile)
        and (mismatch is None or bool(row.get("mismatch")) is mismatch)
    ]
    items.sort(key=lambda row: _text(row.get("id")))
    items.sort(key=lambda row: _text(row.get("recorded_at")), reverse=True)
    return items[:limit]


def _scope_focus(profile: dict) -> str:
    stored = _text(profile.get("focus"))
    if stored:
        return stored
    for entry in list(profile.get("in_scope") or []) + list(
        profile.get("out_of_scope") or []
    ):
        text = _text(entry)
        if text.casefold().startswith("focus:"):
            value = text.split(":", 1)[1].strip()
            if value:
                return value
    return ""


async def build_guardrail_report(
    *,
    profiles: list | None = None,
    runs: list | None = None,
    kill_switch: object = None,
    now: datetime | str | None = None,
) -> dict:
    """Build guardrail metrics and alerts from profiles, audit runs and kill switch."""
    warnings: list[str] = []
    if profiles is None:
        try:
            profiles = await scope_profiles.list_profiles()
        except Exception as exc:  # noqa: BLE001 - report is fail-soft
            logger.warning("guardrails: could not load profiles: %s", exc)
            profiles, warnings = [], [*warnings, "profiles unavailable"]
    if runs is None:
        try:
            runs = await list_run_audits(limit=200)
        except Exception as exc:  # noqa: BLE001
            logger.warning("guardrails: could not load run audits: %s", exc)
            runs, warnings = [], [*warnings, "runs unavailable"]
    if kill_switch is None:
        try:
            kill_switch = await agent_skills.get_skill_kill_switch()
        except Exception as exc:  # noqa: BLE001
            logger.warning("guardrails: could not load kill switch: %s", exc)
            kill_switch, warnings = {}, [*warnings, "kill_switch unavailable"]

    profile_rows, alerts = [], []
    for profile in profiles if isinstance(profiles, list) else []:
        if not isinstance(profile, dict) or not _profile(profile.get("name")):
            continue
        name = _profile(profile.get("name"))
        focus = _scope_focus(profile)
        focus_feature = _text(profile.get("focus_feature")) or None
        source = "profile" if focus else ""
        if not focus:
            try:
                areas = await focus_areas.list_focus_areas(profile=name)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "guardrails: focus-area lookup failed for %s: %s", name, exc
                )
                areas = {}
            active = _text(areas.get("active")) if isinstance(areas, dict) else ""
            if active:
                focus, source = active, "focus_area"
                features = areas.get("features") if isinstance(areas, dict) else {}
                focus_feature = (
                    _text(features.get(active)) if isinstance(features, dict) else ""
                ) or focus_feature
        missing = not focus
        profile_rows.append(
            {
                "profile": name,
                "label": _text(profile.get("label")) or name,
                "focus": focus or None,
                "focus_feature": focus_feature,
                "source": source or "none",
                "missing_focus": missing,
            }
        )
        FOCUS_MISSING_GAUGE.labels(profile=name).set(1 if missing else 0)
        if missing:
            alerts.append(
                {
                    "kind": "missing_focus",
                    "severity": "warning",
                    "profile": name,
                    "message": f"Profile '{name}' has no focus set.",
                    "run_ids": [],
                    "reasons": [],
                }
            )

    runs_list = [
        run for run in (runs if isinstance(runs, list) else []) if isinstance(run, dict)
    ]
    runs_per_profile: dict[str, int] = {}
    mismatches_by_profile: dict[str, int] = {}
    mismatches_by_reason: dict[str, int] = {}
    skills_by_scope: dict[str, int] = {}
    leaks: dict[str, dict] = defaultdict(lambda: {"run_ids": [], "reasons": set()})
    mismatch_total = 0
    for run in runs_list:
        profile = _profile(run.get("profile")) or "unknown"
        runs_per_profile[profile] = runs_per_profile.get(profile, 0) + 1
        reasons = [
            _text(reason)
            for reason in run.get("mismatch_reasons") or []
            if _text(reason)
        ]
        if run.get("mismatch") or reasons:
            mismatch_total += 1
            mismatches_by_profile[profile] = mismatches_by_profile.get(profile, 0) + 1
            for reason in dict.fromkeys(reasons):
                mismatches_by_reason[reason] = mismatches_by_reason.get(reason, 0) + 1
        for skill in run.get("skills") or []:
            if isinstance(skill, dict):
                scope = _text(skill.get("scope")) or "unknown"
                skills_by_scope[scope] = skills_by_scope.get(scope, 0) + 1
        leaked = set(reasons) & _LEAK_REASONS or (
            {"profile_mismatch"} if run.get("cross_profile_leakage") else set()
        )
        if leaked:
            leaks[profile]["run_ids"].append(_text(run.get("id")))
            leaks[profile]["reasons"].update(leaked)
    for profile, leak in sorted(leaks.items()):
        run_ids = sorted(value for value in leak["run_ids"] if value)
        reasons = sorted(leak["reasons"])
        alerts.append(
            {
                "kind": "cross_profile_leakage",
                "severity": "critical",
                "profile": profile,
                "message": (
                    f"Cross-profile leakage detected in {len(run_ids)} run(s) for profile "
                    f"'{profile}': {', '.join(reasons)}."
                ),
                "run_ids": run_ids,
                "reasons": reasons,
            }
        )
    alerts.sort(key=lambda alert: (alert["kind"], alert["profile"]))
    kill_summary, _ = _kill_switch_summary(kill_switch)
    update_kill_switch_metric(kill_switch)
    for alert in alerts:
        GUARDRAIL_ALERTS.labels(profile=alert["profile"], kind=alert["kind"]).set(1)
    return {
        "profiles": profile_rows,
        "metrics": {
            "runs_per_profile": dict(sorted(runs_per_profile.items())),
            "focus_inheritance_mismatches": mismatch_total,
            "mismatches_by_profile": dict(sorted(mismatches_by_profile.items())),
            "mismatches_by_reason": dict(sorted(mismatches_by_reason.items())),
            "skills_injected_per_scope": dict(sorted(skills_by_scope.items())),
            "kill_switch": kill_summary,
        },
        "alerts": alerts,
        "recent_runs": sorted(
            runs_list,
            key=lambda run: (_text(run.get("recorded_at")), _text(run.get("id"))),
            reverse=True,
        )[:50],
        "warnings": warnings,
        "checked_at": _now(now),
    }


async def emit_guardrail_alerts(report: dict) -> dict:
    """Push guardrail alerts through the existing notification path (fail-soft)."""
    alerts = report.get("alerts") if isinstance(report, dict) else []
    pushed, failed, errors = 0, 0, []
    for alert in alerts if isinstance(alerts, list) else []:
        if not isinstance(alert, dict):
            continue
        title = f"⚠️ Profile guardrail: {alert.get('kind', 'alert')} ({alert.get('profile', '')})"
        try:
            await send_notification(title, _text(alert.get("message")), ADMIN_URL)
            pushed += 1
        except Exception as exc:  # noqa: BLE001 - notification failures are reported
            failed += 1
            errors.append(_text(alert.get("profile")) or "unknown")
            logger.warning("guardrails: alert push failed: %s", exc)
    return {"pushed": pushed, "failed": failed, "errors": errors}


async def check_profile_guardrails(*, notify: bool = False, **kwargs) -> dict:
    report = await build_guardrail_report(**kwargs)
    if notify:
        report = {**report, "notifications": await emit_guardrail_alerts(report)}
    return report


run_guardrail_check = check_profile_guardrails
