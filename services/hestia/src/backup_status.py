"""Backup CronJob status queried via the in-cluster Kubernetes API."""

import asyncio
import logging
from datetime import datetime, timezone

from cluster_nodes import _build_headers, _fetch_json

logger = logging.getLogger(__name__)

BACKUP_NAMESPACE = "backups"
CRONJOBS_API = (
    "https://kubernetes.default.svc/apis/batch/v1/namespaces/backups/cronjobs"
)
JOBS_API = "https://kubernetes.default.svc/apis/batch/v1/namespaces/backups/jobs"
RESTORE_CHECK_NAME = "homelab-backup-check"


def _failure(message: str) -> dict:
    return {
        "healthy": False,
        "backups": [],
        "restore_status": "unverified",
        "alerts": [{"name": "hestia", "message": message}],
    }


def _job_status(job: dict) -> str:
    status = job.get("status", {})
    if not isinstance(status, dict):
        return "unknown"
    if isinstance(status.get("failed"), int) and status["failed"] > 0:
        return "failed"
    if isinstance(status.get("succeeded"), int) and status["succeeded"] > 0:
        return "success"
    return "unknown"


async def get_backup_status() -> dict:
    """Return backup CronJob status and restore readiness."""
    headers = _build_headers()
    if headers is None:
        logger.warning("No service account token found — not running in-cluster")
        return _failure("Not running in-cluster")

    loop = asyncio.get_running_loop()
    cronjobs_data, jobs_data = await loop.run_in_executor(
        None,
        lambda: (
            _fetch_json(CRONJOBS_API, headers),
            _fetch_json(JOBS_API, headers),
        ),
    )

    if cronjobs_data is None:
        logger.warning("Failed to fetch backup CronJobs from Kubernetes API")
        return _failure("Kubernetes API unreachable")
    if jobs_data is None:
        logger.warning("Failed to fetch backup Jobs from Kubernetes API")

    cronjob_items = (
        cronjobs_data.get("items", []) if isinstance(cronjobs_data, dict) else []
    )
    job_items = jobs_data.get("items", []) if isinstance(jobs_data, dict) else []

    jobs_by_cronjob: dict[str, list[dict]] = {}
    for job in job_items:
        if not isinstance(job, dict):
            continue
        metadata = job.get("metadata", {})
        if not isinstance(metadata, dict):
            continue
        owner_references = metadata.get("ownerReferences", [])
        if not isinstance(owner_references, list) or not owner_references:
            continue
        owner = owner_references[0]
        if (
            isinstance(owner, dict)
            and owner.get("kind") == "CronJob"
            and owner.get("name")
        ):
            jobs_by_cronjob.setdefault(owner["name"], []).append(job)

    backups = []
    for cronjob in cronjob_items:
        if not isinstance(cronjob, dict):
            continue

        metadata = cronjob.get("metadata", {})
        spec = cronjob.get("spec", {})
        cronjob_status = cronjob.get("status", {})
        if not isinstance(metadata, dict):
            metadata = {}
        if not isinstance(spec, dict):
            spec = {}
        if not isinstance(cronjob_status, dict):
            cronjob_status = {}

        name = metadata.get("name")
        if not name:
            continue

        jobs = jobs_by_cronjob.get(name, [])
        latest_job = max(
            jobs,
            key=lambda job: str(
                (job.get("metadata", {}) or {}).get("creationTimestamp", "")
            ),
            default=None,
        )

        status = _job_status(latest_job) if latest_job else "never_run"
        latest_metadata = latest_job.get("metadata", {}) if latest_job else {}
        latest_status = latest_job.get("status", {}) if latest_job else {}
        if not isinstance(latest_metadata, dict):
            latest_metadata = {}
        if not isinstance(latest_status, dict):
            latest_status = {}

        backups.append(
            {
                "name": name,
                "schedule": spec.get("schedule"),
                "suspend": bool(spec.get("suspend", False)),
                "last_schedule": cronjob_status.get("lastScheduleTime"),
                "last_success": cronjob_status.get("lastSuccessfulTime"),
                "status": status,
                "healthy": status == "success",
                "last_job": (
                    {
                        "name": latest_metadata.get("name"),
                        "succeeded": latest_status.get("succeeded", 0),
                        "failed": latest_status.get("failed", 0),
                        "start_time": latest_status.get("startTime"),
                        "completion_time": latest_status.get("completionTime"),
                    }
                    if latest_job
                    else None
                ),
            }
        )

    restore_entry = next(
        (backup for backup in backups if backup["name"] == RESTORE_CHECK_NAME),
        None,
    )
    if restore_entry and restore_entry["status"] == "success":
        restore_status = "verified"
    elif restore_entry and restore_entry["status"] == "failed":
        restore_status = "failed"
    else:
        restore_status = "unverified"

    alerts = [
        {
            "name": backup["name"],
            "message": f"Backup {backup['name']} last run {backup['status']}",
        }
        for backup in backups
        if backup["status"] in {"failed", "never_run"}
    ]

    return {
        "healthy": all(backup["healthy"] for backup in backups)
        and restore_status == "verified",
        "backups": backups,
        "restore_status": restore_status,
        "restore_check": RESTORE_CHECK_NAME,
        "alerts": alerts,
        "checked_at": datetime.now(timezone.utc).isoformat(),
    }
