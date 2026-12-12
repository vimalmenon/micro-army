from __future__ import annotations

from dataclasses import dataclass
from math import ceil

from config import settings

HEALTHY = "healthy"
WARNING = "warning"
CRITICAL = "critical"


@dataclass
class HealthMetric:
    key: str
    label: str
    unit: str
    value: float | None
    warn: float | None
    critical: float | None
    direction: str
    status: str


def classify(
    value: float | None,
    warn: float | None,
    critical: float | None,
    direction: str,
) -> str:
    if value is None:
        return HEALTHY

    if direction == "higher_is_worse":
        if critical is not None and value >= critical:
            return CRITICAL
        if warn is not None and value >= warn:
            return WARNING
    else:
        if critical is not None and value <= critical:
            return CRITICAL
        if warn is not None and value <= warn:
            return WARNING

    return HEALTHY


def _fraction_down(dependencies: list[dict]) -> float:
    if not dependencies:
        return 0.0
    return sum(dependency["status"] != "up" for dependency in dependencies) / len(
        dependencies
    )


def _p95_latency(dependencies: list[dict]) -> float | None:
    latencies = sorted(
        dependency["latency_ms"]
        for dependency in dependencies
        if dependency["latency_ms"] is not None
    )
    if not latencies:
        return None
    return latencies[ceil(0.95 * len(latencies)) - 1]


def build_health_metrics(
    dependencies: list[dict], uptime_seconds: int
) -> list[HealthMetric]:
    uptime_value = float(uptime_seconds)
    error_rate_value = round(_fraction_down(dependencies), 3)
    latency = _p95_latency(dependencies)
    latency_value = round(latency, 1) if latency is not None else None

    metrics = [
        (
            "uptime",
            "Uptime",
            "s",
            uptime_value,
            settings.self_health_uptime_warn_seconds,
            settings.self_health_uptime_critical_seconds,
            "lower_is_worse",
        ),
        (
            "error_rate",
            "Error rate",
            "ratio",
            error_rate_value,
            settings.self_health_error_rate_warn,
            settings.self_health_error_rate_critical,
            "higher_is_worse",
        ),
        (
            "latency",
            "Latency (p95)",
            "ms",
            latency_value,
            settings.self_health_latency_warn_ms,
            settings.self_health_latency_critical_ms,
            "higher_is_worse",
        ),
    ]

    return [
        HealthMetric(
            key=key,
            label=label,
            unit=unit,
            value=value,
            warn=warn,
            critical=critical,
            direction=direction,
            status=classify(value, warn, critical, direction),
        )
        for key, label, unit, value, warn, critical, direction in metrics
    ]
