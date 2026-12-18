"""Cluster-wide CronJob schedules queried via the in-cluster Kubernetes API."""

import asyncio
import logging

from cluster_nodes import _build_headers, _fetch_json

logger = logging.getLogger(__name__)

CLUSTER_CRONJOBS_API = "https://kubernetes.default.svc/apis/batch/v1/cronjobs"


def _schedule_from_cronjob(cronjob: dict) -> dict | None:
    if not isinstance(cronjob, dict):
        return None

    metadata = cronjob.get("metadata")
    spec = cronjob.get("spec", {})
    status = cronjob.get("status", {})
    if not all(isinstance(field, dict) for field in (metadata, spec, status)):
        return None

    name = metadata.get("name")
    namespace = metadata.get("namespace")
    if not (
        isinstance(name, str) and name and isinstance(namespace, str) and namespace
    ):
        return None

    return {
        "name": name,
        "namespace": namespace,
        "cron_expr": spec.get("schedule"),
        "timezone": spec.get("timeZone") or None,
        "enabled": not bool(spec.get("suspend", False)),
        "last_schedule_time": status.get("lastScheduleTime") or None,
    }


async def list_cluster_cronjobs() -> list[dict]:
    """List CronJob schedules across all namespaces, if Kubernetes is available."""
    headers = _build_headers()
    if headers is None:
        logger.warning("No service account token found for cluster CronJob listing")
        return []

    loop = asyncio.get_running_loop()
    data = await loop.run_in_executor(None, _fetch_json, CLUSTER_CRONJOBS_API, headers)
    if not isinstance(data, dict):
        logger.warning("Failed to fetch cluster CronJobs from Kubernetes API")
        return []

    items = data.get("items", [])
    if not isinstance(items, list):
        logger.warning("Invalid cluster CronJob list from Kubernetes API")
        return []

    schedules = []
    for item in items:
        schedule = _schedule_from_cronjob(item)
        if schedule is not None:
            schedules.append(schedule)
    return sorted(schedules, key=lambda item: (item["namespace"], item["name"]))
