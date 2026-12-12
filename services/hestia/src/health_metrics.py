from __future__ import annotations

from dataclasses import dataclass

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


def build_health_metrics(
    uptime_seconds: int, error_rate: float | None, latency_ms: float | None
) -> list[HealthMetric]:
    metrics = [
        (
            "uptime",
            "Uptime",
            "s",
            float(uptime_seconds),
            settings.self_health_uptime_warn_seconds,
            settings.self_health_uptime_critical_seconds,
            "lower_is_worse",
        ),
        (
            "error_rate",
            "Error rate",
            "ratio",
            error_rate,
            settings.self_health_error_rate_warn,
            settings.self_health_error_rate_critical,
            "higher_is_worse",
        ),
        (
            "latency",
            "Latency (p95)",
            "ms",
            latency_ms,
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
