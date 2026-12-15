"""Scheduled synthetic dependency health probes for Hestia."""

import asyncio
import logging
import time
from datetime import datetime, timezone

import httpx
from prometheus_client import Gauge
from shared.correlation import correlation_headers
from shared.health import CheckStatus

from clio_client import get_item
from config import settings
from health_probe_models import DependencyProbe, HealthProbeConfig, ProbeResult

logger = logging.getLogger(__name__)

PROBE_UP = Gauge(
    "health_probe_up",
    "Reachability of a synthetic dependency probe (1=up, 0=down).",
    ["dependency"],
)
PROBE_LATENCY_SECONDS = Gauge(
    "health_probe_latency_seconds",
    "Latency of a synthetic dependency probe in seconds.",
    ["dependency"],
)

_runner_task: asyncio.Task | None = None


def _now() -> str:
    """Return the current UTC time as an ISO-8601 string."""
    return datetime.now(timezone.utc).isoformat()


def _default_dependencies() -> list[DependencyProbe]:
    """Build the default Hestia dependency probe set."""
    return [
        DependencyProbe(name="clio", url=f"{settings.clio_svc_url.rstrip('/')}/health"),
        DependencyProbe(
            name="pythia", url=f"{settings.pythia_svc_url.rstrip('/')}/health"
        ),
        DependencyProbe(
            name="athena", url=f"{settings.athena_svc_url.rstrip('/')}/health"
        ),
        DependencyProbe(
            name="hermes", url=f"{settings.hermes_svc_url.rstrip('/')}/health"
        ),
        DependencyProbe(
            name="prometheus",
            url=f"{settings.prometheus_svc_url.rstrip('/')}/-/ready",
        ),
        DependencyProbe(name="loki", url=f"{settings.loki_svc_url.rstrip('/')}/ready"),
    ]


def build_default_config(service: str = "hestia") -> HealthProbeConfig:
    """Build the default synthetic health probe configuration."""
    return HealthProbeConfig(
        service=service,
        interval_seconds=settings.health_probe_interval_seconds,
        dependencies=_default_dependencies(),
    )


async def load_probe_config() -> HealthProbeConfig:
    """Load a valid Clio probe override, falling back to defaults."""
    try:
        item = await get_item("health-probe-config", "hestia")
        if not item or not isinstance(item.get("dependencies"), list):
            raise ValueError("missing or invalid dependencies")
        return HealthProbeConfig.model_validate(item)
    except Exception as exc:
        logger.warning("Using default health probe config: %s", exc)
        return build_default_config()


async def _probe_dependency(
    client: httpx.AsyncClient, probe: DependencyProbe
) -> ProbeResult:
    """Run one HTTP dependency probe without propagating failures."""
    start = time.monotonic()
    try:
        response = await client.get(
            probe.url,
            timeout=probe.timeout_seconds,
            headers=correlation_headers(),
        )
        latency_ms = round((time.monotonic() - start) * 1000, 1)
        if response.is_success:
            return ProbeResult(
                name=probe.name,
                status=CheckStatus.OK,
                latency_ms=latency_ms,
                checked_at=_now(),
            )
        return ProbeResult(
            name=probe.name,
            status=CheckStatus.FAIL,
            latency_ms=latency_ms,
            error=f"HTTP {response.status_code}",
            checked_at=_now(),
        )
    except httpx.TimeoutException:
        return ProbeResult(
            name=probe.name,
            status=CheckStatus.FAIL,
            error="timed out",
            checked_at=_now(),
        )
    except Exception as exc:
        return ProbeResult(
            name=probe.name,
            status=CheckStatus.FAIL,
            error=str(exc),
            checked_at=_now(),
        )


async def run_probes(
    config: HealthProbeConfig | None = None,
) -> list[ProbeResult]:
    """Run configured dependency probes concurrently and update metrics."""
    cfg = config or await load_probe_config()
    probes = []
    for probe in cfg.dependencies:
        if not probe.url.strip():
            logger.warning("Skipping health probe with empty URL: %s", probe.name)
            continue
        probes.append(probe)

    async with httpx.AsyncClient() as client:
        gathered = await asyncio.gather(
            *(_probe_dependency(client, probe) for probe in probes),
            return_exceptions=True,
        )

    results = []
    for probe, result in zip(probes, gathered):
        if isinstance(result, Exception):
            result = ProbeResult(
                name=probe.name,
                status=CheckStatus.FAIL,
                error=str(result),
                checked_at=_now(),
            )
        results.append(result)
        PROBE_UP.labels(dependency=result.name).set(
            1.0 if result.status == CheckStatus.OK else 0.0
        )
        if result.latency_ms is not None:
            PROBE_LATENCY_SECONDS.labels(dependency=result.name).set(
                result.latency_ms / 1000.0
            )
        if result.status == CheckStatus.OK:
            logger.info("Health probe succeeded: %s", result.name)
        else:
            logger.error("Health probe failed: %s: %s", result.name, result.error)
    return results


async def _probe_loop(interval_seconds: int) -> None:
    """Run probes repeatedly until the task is cancelled."""
    while True:
        try:
            await run_probes()
        except Exception:
            logger.error("Health probe loop iteration failed", exc_info=True)
        await asyncio.sleep(interval_seconds)


async def start_probe_runner() -> None:
    """Start the scheduled probe runner if enabled and not already running."""
    global _runner_task
    if not settings.health_probe_enabled:
        logger.info("Health probe runner disabled")
        return
    if _runner_task is not None and not _runner_task.done():
        return
    _runner_task = asyncio.create_task(
        _probe_loop(settings.health_probe_interval_seconds)
    )
    logger.info("Health probe runner started")


async def stop_probe_runner() -> None:
    """Stop the scheduled probe runner if it exists."""
    global _runner_task
    if _runner_task is not None:
        _runner_task.cancel()
        try:
            await _runner_task
        except asyncio.CancelledError:
            pass
        _runner_task = None
