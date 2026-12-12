from __future__ import annotations

import asyncio
import os
import resource
import time
from dataclasses import asdict
from datetime import datetime, timezone

import httpx
from shared.correlation import correlation_headers

from config import settings
from health_metrics import build_health_metrics
from service_health import get_deployment_images

_START_TIME = time.monotonic()


def get_process_health() -> dict:
    return {
        "uptime_seconds": int(time.monotonic() - _START_TIME),
        "memory_rss_mb": round(
            resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 1
        ),
        "pid": os.getpid(),
    }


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
    images = await asyncio.get_running_loop().run_in_executor(
        None, get_deployment_images
    )

    return {
        "service": "hestia",
        "status": (
            "healthy"
            if all(d["status"] == "up" for d in dependencies)
            else "degraded"
        ),
        "version": images.get("hestia", ""),
        **process_health,
        "dependencies": dependencies,
        "metrics": [
            asdict(metric)
            for metric in build_health_metrics(
                dependencies, process_health["uptime_seconds"]
            )
        ],
        "checked_at": datetime.now(timezone.utc).isoformat(),
    }
