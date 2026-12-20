from __future__ import annotations

import asyncio
import logging
import math
import os
import resource
import shutil
import time
from dataclasses import asdict
from datetime import datetime, timezone

import httpx
from shared.correlation import correlation_headers

from config import settings
from health_metrics import build_health_metrics
from prometheus_api import query
from service_health import get_deployment_images

logger = logging.getLogger(__name__)

_START_TIME = time.monotonic()
ROOT_DISK_USAGE_ALERT_THRESHOLD = 80.0
ROOT_DISK_THRESHOLD_PERCENT = ROOT_DISK_USAGE_ALERT_THRESHOLD
DISK_USAGE_ALERT_THRESHOLD = ROOT_DISK_USAGE_ALERT_THRESHOLD


def check_root_disk_usage(
    path: str = "/", threshold_percent: float = ROOT_DISK_USAGE_ALERT_THRESHOLD
) -> dict[str, float | bool | str | None]:
    """Return root-disk usage percent and whether it meets the 80% alert threshold."""
    try:
        usage = shutil.disk_usage(path)
        percent_used = (usage.used / usage.total * 100.0) if usage.total else 0.0
        percent_used = round(percent_used, 2)
        return {
            "usage": percent_used,
            "alert": percent_used >= threshold_percent,
            "threshold_percent": threshold_percent,
        }
    except Exception as exc:
        logger.error("Root disk usage check failed: %s", exc, exc_info=True)
        return {
            "usage": None,
            "alert": False,
            "threshold_percent": threshold_percent,
            "error": str(exc),
        }


get_root_disk_usage = check_root_disk_usage
root_disk_usage_check = check_root_disk_usage
disk_usage_check = check_root_disk_usage


def get_process_health() -> dict:
    return {
        "uptime_seconds": int(time.monotonic() - _START_TIME),
        "memory_rss_mb": round(
            resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 1
        ),
        "pid": os.getpid(),
    }


def _scalar(result: list[dict]) -> float | None:
    if not isinstance(result, list) or not result:
        return None

    value = result[0].get("value")
    if not isinstance(value, list) or len(value) < 2:
        return None

    try:
        scalar = float(value[1])
    except (TypeError, ValueError):
        return None

    return scalar if math.isfinite(scalar) else None


async def _collect_error_rate() -> float | None:
    try:
        errors_result = await query(
            'sum(rate(http_requests_total{namespace="microservices", service="hestia", status=~"5.."}[5m]))'
        )
        total_result = await query(
            'sum(rate(http_requests_total{namespace="microservices", service="hestia"}[5m]))'
        )
    except Exception:
        logger.warning("Failed to collect hestia HTTP error rate", exc_info=True)
        return None

    errors = _scalar(errors_result)
    total = _scalar(total_result)

    if errors is None or total is None or total == 0:
        return 0.0

    return round(errors / total, 3)


async def _collect_latency_ms() -> float | None:
    try:
        result = await query(
            'histogram_quantile(0.95, sum(rate(http_request_duration_seconds_bucket{namespace="microservices", service="hestia"}[5m])) by (le))'
        )
    except Exception:
        logger.warning("Failed to collect hestia HTTP latency", exc_info=True)
        return None

    seconds = _scalar(result)
    return round(seconds * 1000, 1) if seconds is not None else None


def _dependencies() -> list[dict[str, str]]:
    return [
        {"name": "clio", "url": f"{settings.clio_svc_url.rstrip('/')}/health"},
        {"name": "pythia", "url": f"{settings.pythia_svc_url.rstrip('/')}/health"},
        {"name": "athena", "url": f"{settings.athena_svc_url.rstrip('/')}/health"},
        {"name": "hermes", "url": f"{settings.hermes_svc_url.rstrip('/')}/health"},
        {
            "name": "prometheus",
            "url": f"{settings.prometheus_svc_url.rstrip('/')}/-/ready",
        },
        {"name": "loki", "url": f"{settings.loki_svc_url.rstrip('/')}/ready"},
    ]


async def _check_dependency(
    client: httpx.AsyncClient, dependency: dict[str, str]
) -> dict:
    start = time.monotonic()
    try:
        response = await client.get(
            dependency["url"],
            timeout=5.0,
            headers=correlation_headers(),
        )
        latency_ms = round((time.monotonic() - start) * 1000, 1)
        if response.is_success:
            return {
                "name": dependency["name"],
                "status": "up",
                "latency_ms": latency_ms,
                "error": None,
            }
        return {
            "name": dependency["name"],
            "status": "error",
            "latency_ms": latency_ms,
            "error": f"HTTP {response.status_code}",
        }
    except httpx.TimeoutException:
        return {
            "name": dependency["name"],
            "status": "down",
            "latency_ms": None,
            "error": None,
        }
    except Exception as exc:
        return {
            "name": dependency["name"],
            "status": "error",
            "latency_ms": None,
            "error": str(exc),
        }


async def check_dependencies() -> list[dict]:
    dependencies = _dependencies()
    async with httpx.AsyncClient(timeout=5.0) as client:
        return await asyncio.gather(
            *(_check_dependency(client, dependency) for dependency in dependencies)
        )


async def get_self_health() -> dict:
    process_health = get_process_health()
    dependencies = await check_dependencies()
    error_rate = await _collect_error_rate()
    latency_ms = await _collect_latency_ms()
    images = await asyncio.get_running_loop().run_in_executor(
        None, get_deployment_images
    )

    return {
        "service": "hestia",
        "status": (
            "healthy" if all(d["status"] == "up" for d in dependencies) else "degraded"
        ),
        "version": images.get("hestia", ""),
        **process_health,
        "dependencies": dependencies,
        "metrics": [
            asdict(metric)
            for metric in build_health_metrics(
                process_health["uptime_seconds"], error_rate, latency_ms
            )
        ],
        "checked_at": datetime.now(timezone.utc).isoformat(),
    }
