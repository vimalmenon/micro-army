import logging
from datetime import datetime, timezone

from clio_client import get_item, put_item, query_items

logger = logging.getLogger(__name__)

APP = "cron-jobs"

SEED_JOBS: list[dict] = [
    {
        "name": "story-classifier",
        "cron_expr": "0 */12 * * *",
        "timezone": "Asia/Hong_Kong",
        "enabled": True,
        "target_type": "service_command",
        "target": "classify_story_features",
        "reporting_medium": "telegram",
        "reporting_target": None,
        "last_run_at": None,
        "last_status": None,
        "last_duration_ms": None,
    },
    {
        "name": "scope-drift",
        "cron_expr": "0 6 * * *",
        "timezone": "Asia/Hong_Kong",
        "enabled": True,
        "target_type": "service_command",
        "target": "scope_drift_report",
        "reporting_medium": "telegram",
        "reporting_target": None,
        "last_run_at": None,
        "last_status": None,
        "last_duration_ms": None,
    },
    {
        "name": "scope-profile-health",
        "cron_expr": "30 6 * * *",
        "timezone": "Asia/Hong_Kong",
        "enabled": True,
        "target_type": "service_command",
        "target": "scope_profile_health",
        "reporting_medium": "none",
        "reporting_target": None,
        "last_run_at": None,
        "last_status": None,
        "last_duration_ms": None,
    },
    {
        "name": "backlog-cleanup",
        "cron_expr": "30 */6 * * *",
        "timezone": "Asia/Hong_Kong",
        "enabled": True,
        "target_type": "service_command",
        "target": "backlog_cleanup_report",
        "reporting_medium": "telegram",
        "reporting_target": None,
        "last_run_at": None,
        "last_status": None,
        "last_duration_ms": None,
    },
    # Registry mirrors only; Kubernetes remains the sole scheduler of record.
    {
        "name": "grooming-pass",
        "cron_expr": "*/25 * * * *",
        "timezone": "Asia/Hong_Kong",
        "enabled": True,
        "target_type": "service_command",
        "target": "grooming_pass",
        "reporting_medium": "none",
        "reporting_target": None,
        "last_run_at": None,
        "last_status": None,
        "last_duration_ms": None,
    },
    {
        "name": "mnemosyne-backup",
        "cron_expr": "0 3 * * *",
        "timezone": "Asia/Hong_Kong",
        "enabled": True,
        "target_type": "service_command",
        "target": "mnemosyne_backup",
        "reporting_medium": "none",
        "reporting_target": None,
        "last_run_at": None,
        "last_status": None,
        "last_duration_ms": None,
    },
    {
        "name": "mnemosyne-restore-check",
        "cron_expr": "0 4 * * 0",
        "timezone": "Asia/Hong_Kong",
        "enabled": True,
        "target_type": "service_command",
        "target": "mnemosyne_restore_check",
        "reporting_medium": "none",
        "reporting_target": None,
        "last_run_at": None,
        "last_status": None,
        "last_duration_ms": None,
    },
    {
        "name": "oracle-parameter-review",
        "cron_expr": "0 3 * * *",
        "timezone": "Asia/Hong_Kong",
        "enabled": True,
        "target_type": "service_command",
        "target": "oracle_parameter_review",
        "reporting_medium": "none",
        "reporting_target": None,
        "last_run_at": None,
        "last_status": None,
        "last_duration_ms": None,
    },
    {
        "name": "scope-allocation-proposal",
        "cron_expr": "0 5 * * *",
        "timezone": "Asia/Hong_Kong",
        "enabled": True,
        "target_type": "service_command",
        "target": "scope_allocation_proposal",
        "reporting_medium": "none",
        "reporting_target": None,
        "last_run_at": None,
        "last_status": None,
        "last_duration_ms": None,
    },
    {
        "name": "code-analysis-sweep",
        "cron_expr": "0 * * * *",
        "timezone": "Asia/Hong_Kong",
        "enabled": True,
        "target_type": "service_command",
        "target": "code_analysis_sweep",
        "reporting_medium": "none",
        "reporting_target": None,
        "last_run_at": None,
        "last_status": None,
        "last_duration_ms": None,
    },
    {
        "name": "qa-feature-scan",
        "cron_expr": "30 4 * * *",
        "timezone": "Asia/Hong_Kong",
        "enabled": True,
        "target_type": "service_command",
        "target": "qa_feature_scan",
        "reporting_medium": "none",
        "reporting_target": None,
        "last_run_at": None,
        "last_status": None,
        "last_duration_ms": None,
    },
    {
        "name": "dependency-map-drift",
        "cron_expr": "0 7 * * *",
        "timezone": "Asia/Hong_Kong",
        "enabled": True,
        "target_type": "service_command",
        "target": "dependency_map_drift",
        "reporting_medium": "none",
        "reporting_target": None,
        "last_run_at": None,
        "last_status": None,
        "last_duration_ms": None,
    },
    {
        "name": "site-review-home",
        "cron_expr": "0 6 * * 1",
        "timezone": "Asia/Hong_Kong",
        "enabled": True,
        "target_type": "service_command",
        "target": "site_review_home",
        "reporting_medium": "none",
        "reporting_target": None,
        "last_run_at": None,
        "last_status": None,
        "last_duration_ms": None,
    },
    {
        "name": "site-review-vimalmenon",
        "cron_expr": "0 6 * * 1",
        "timezone": "Asia/Hong_Kong",
        "enabled": True,
        "target_type": "service_command",
        "target": "site_review_vimalmenon",
        "reporting_medium": "none",
        "reporting_target": None,
        "last_run_at": None,
        "last_status": None,
        "last_duration_ms": None,
    },
    {
        "name": "suggest-next-refresh",
        "cron_expr": "15 * * * *",
        "timezone": "Asia/Hong_Kong",
        "enabled": True,
        "target_type": "service_command",
        "target": "suggest_next_refresh",
        "reporting_medium": "none",
        "reporting_target": None,
        "last_run_at": None,
        "last_status": None,
        "last_duration_ms": None,
    },
    {
        "name": "ux-story-generator",
        "cron_expr": "0 */3 * * *",
        "timezone": "Asia/Hong_Kong",
        "enabled": True,
        "target_type": "service_command",
        "target": "ux_story_generator",
        "reporting_medium": "none",
        "reporting_target": None,
        "last_run_at": None,
        "last_status": None,
        "last_duration_ms": None,
    },
    {
        "name": "daily-digest",
        "cron_expr": "0 4 * * *",
        "timezone": "UTC",
        "enabled": True,
        "target_type": "service_command",
        "target": "daily_digest",
        "reporting_medium": "none",
        "reporting_target": None,
        "last_run_at": None,
        "last_status": None,
        "last_duration_ms": None,
    },
    {
        "name": "agent-self-improvement-daily",
        "cron_expr": "0 2 * * *",
        "timezone": "Asia/Hong_Kong",
        "enabled": True,
        "target_type": "service_command",
        "target": "agent_self_improvement_daily",
        "reporting_medium": "none",
        "reporting_target": None,
        "last_run_at": None,
        "last_status": None,
        "last_duration_ms": None,
    },
    {
        "name": "agent-self-improvement-alerts",
        "cron_expr": "30 * * * *",
        "timezone": "Asia/Hong_Kong",
        "enabled": True,
        "target_type": "service_command",
        "target": "agent_self_improvement_alerts",
        "reporting_medium": "none",
        "reporting_target": None,
        "last_run_at": None,
        "last_status": None,
        "last_duration_ms": None,
    },
    {
        "name": "health-alert-check",
        "cron_expr": "*/15 * * * *",
        "timezone": "Asia/Hong_Kong",
        "enabled": True,
        "target_type": "service_command",
        "target": "health_alert_check",
        "reporting_medium": "none",
        "reporting_target": None,
        "last_run_at": None,
        "last_status": None,
        "last_duration_ms": None,
    },
    {
        "name": "story-finisher",
        "cron_expr": "*/15 * * * *",
        "timezone": "Asia/Hong_Kong",
        "enabled": True,
        "target_type": "service_command",
        "target": "story_finisher",
        "reporting_medium": "telegram",
        "reporting_target": None,
        "last_run_at": None,
        "last_status": None,
        "last_duration_ms": None,
    },
    {
        "name": "ai-po-digest",
        "cron_expr": "30 8 * * *",
        "timezone": "Asia/Hong_Kong",
        "enabled": True,
        "target_type": "service_command",
        "target": "ai_po_digest",
        "reporting_medium": "telegram",
        "reporting_target": None,
        "last_run_at": None,
        "last_status": None,
        "last_duration_ms": None,
    },
    {
        "name": "weight-check-reminder",
        "cron_expr": "15 6 * * 1",
        "timezone": "Asia/Hong_Kong",
        "enabled": True,
        "target_type": "service_command",
        "target": "weight_check_reminder",
        "reporting_medium": "none",
        "reporting_target": None,
        "last_run_at": None,
        "last_status": None,
        "last_duration_ms": None,
    },
    {
        "name": "weekly-backup-check",
        "cron_expr": "0 10 * * 6",
        "timezone": "Asia/Hong_Kong",
        "enabled": True,
        "target_type": "service_command",
        "target": "weekly_backup_check",
        "reporting_medium": "telegram",
        "reporting_target": None,
        "last_run_at": None,
        "last_status": None,
        "last_duration_ms": None,
    },
]


def _without_keys(item: dict) -> dict:
    """Return a registry item without Clio key metadata."""
    return {key: value for key, value in item.items() if key not in {"app", "id"}}


async def seed_registry() -> list[str]:
    """Create missing seed jobs and return the names created."""
    created: list[str] = []
    for seed in SEED_JOBS:
        try:
            if await get_item(APP, seed["name"]) is not None:
                continue
            now = datetime.now(timezone.utc).isoformat()
            job = {**seed, "created_at": now, "updated_at": now}
            await put_item(APP, seed["name"], **job)
            created.append(seed["name"])
            logger.info("created seed cron job %s", seed["name"])
        except Exception as exc:
            logger.warning("failed to seed cron job %s: %s", seed["name"], exc)
    return created


async def list_jobs() -> list[dict]:
    """Return all registered jobs sorted by name."""
    items = [_without_keys(item) for item in await query_items(APP)]
    return sorted(items, key=lambda item: item.get("name", ""))


async def get_job(name: str) -> dict | None:
    """Return one registered job by name."""
    item = await get_item(APP, name)
    return None if item is None else _without_keys(item)


async def update_job(name: str, fields: dict) -> dict | None:
    """Merge fields into an existing registered job."""
    existing = await get_job(name)
    if existing is None:
        return None
    merged = {
        **existing,
        **fields,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    await put_item(APP, name, **merged)
    return merged


async def set_enabled(name: str, enabled: bool) -> dict | None:
    """Set the enabled state of an existing registered job."""
    return await update_job(name, {"enabled": enabled})
