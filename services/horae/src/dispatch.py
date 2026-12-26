"""Dispatch registered Horae jobs to approved HTTP targets."""

import logging
import time
from datetime import datetime, timezone

import httpx
from config import settings
from cron_validation import HTTP_TARGET_ALLOWLIST
from registry import update_job

logger = logging.getLogger(__name__)

CODE_ANALYSIS_SWEEP_TIMEOUT = 660.0
QA_FEATURE_SCAN_TIMEOUT = 300.0
DEFAULT_DISPATCH_TIMEOUT = 60.0

SERVICE_COMMAND_ENDPOINTS: dict[str, tuple[str | None, str | None]] = {
    "classify_story_features": ("POST", "/api/v1/internal/story-features/classify"),
    "scope_drift_report": ("POST", "/api/v1/internal/scope-drift"),
    "scope_profile_health": ("POST", "/api/v1/internal/scope-profile-health"),
    "backlog_cleanup_report": ("POST", "/api/v1/internal/backlog-cleanup"),
    "grooming_pass": ("POST", "/internal/grooming/pass"),
    "oracle_parameter_review": ("POST", "/api/v1/internal/oracle-parameter-review"),
    "scope_allocation_proposal": ("POST", "/api/v1/internal/scope-allocation-proposal"),
    "code_analysis_sweep": ("POST", "/api/v1/internal/code-analysis/sweep"),
    "qa_feature_scan": ("POST", "/api/v1/internal/qa/analyze"),
    "dependency_map_drift": ("POST", "/api/v1/internal/dependency-map-drift"),
    "site_review_home": ("POST", "/api/v1/internal/site-review-home"),
    "site_review_vimalmenon": ("POST", "/api/v1/internal/site-review-vimalmenon"),
    "suggest_next_refresh": ("POST", "/api/v1/internal/suggest-next-refresh"),
    "ux_story_generator": ("POST", "/api/v1/internal/ux-story-generator"),
    "daily_digest": ("POST", "/api/v1/digest/generate"),
    "agent_lessons_digest": ("POST", "/api/v1/internal/agent-lessons/digest"),
    "agent_self_improvement_daily": (
        "POST",
        "/api/v1/internal/agent-self-improvement/daily",
    ),
    "agent_self_improvement_alerts": (
        "POST",
        "/api/v1/internal/agent-self-improvement/alerts/check",
    ),
    "health_alert_check": ("POST", "/api/v1/self-health/check"),
    "story_finisher": ("POST", "/api/v1/internal/in-progress-refresh"),
    "ai_po_digest": ("POST", "/po/digest"),
    "weight_check_reminder": ("POST", "/api/v1/internal/weight-check"),
    "weekly_backup_check": ("GET", "/api/v1/backups/status"),
    # Mnemosyne backup and restore-check run in-pod and have no HTTP endpoints.
}


def resolve_target(target_type: str, target: str) -> tuple[str, str, dict]:
    """Resolve a job target to an HTTP method, URL, and headers."""
    if target_type == "http":
        if not target.startswith(HTTP_TARGET_ALLOWLIST):
            raise ValueError(f"unsupported HTTP target: {target}")
        return "POST", target, {}

    if target_type == "service_command":
        method, path = SERVICE_COMMAND_ENDPOINTS.get(target, (None, None))
        if method is None:
            raise ValueError(f"service command not wired: {target}")
        headers = (
            {"X-API-Key": settings.hestia_api_key} if settings.hestia_api_key else {}
        )
        return method, f"{settings.hestia_svc_url.rstrip('/')}{path}", headers

    raise ValueError(f"unknown target_type: {target_type}")


async def run_dispatch(job: dict) -> dict:
    """Invoke a job target and return its dispatch result."""
    method, url, headers = resolve_target(job["target_type"], job["target"])
    start = time.perf_counter()
    if job.get("target") == "code_analysis_sweep":
        timeout = CODE_ANALYSIS_SWEEP_TIMEOUT
    elif job.get("target") == "qa_feature_scan":
        timeout = QA_FEATURE_SCAN_TIMEOUT
    else:
        timeout = DEFAULT_DISPATCH_TIMEOUT

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.request(method, url, headers=headers)

        duration_ms = int((time.perf_counter() - start) * 1000)
        if not 200 <= response.status_code < 300:
            return {
                "status": "failed",
                "duration_ms": duration_ms,
                "body": None,
                "error": f"target returned {response.status_code}",
            }

        return {
            "status": "success",
            "duration_ms": duration_ms,
            "body": response.json() if response.content else None,
            "error": None,
        }
    except Exception as exc:
        duration_ms = int((time.perf_counter() - start) * 1000)
        logger.warning("dispatch failed for %s: %s", job.get("name"), exc)
        return {
            "status": "failed",
            "duration_ms": duration_ms,
            "body": None,
            "error": str(exc),
        }


async def record_run(job_name: str, status: str, duration_ms: int) -> dict | None:
    """Persist the outcome of a dispatch attempt."""
    return await update_job(
        job_name,
        {
            "last_run_at": datetime.now(timezone.utc).isoformat(),
            "last_status": status,
            "last_duration_ms": duration_ms,
        },
    )
