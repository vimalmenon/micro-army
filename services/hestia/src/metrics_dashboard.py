"""Prometheus-backed metrics for the admin dashboard."""

import logging

from prometheus_api import query_range
from service_history import _CONTAINER_NAME

logger = logging.getLogger(__name__)


def _merge_series(series: list[dict]) -> list[dict]:
    """Sum values across Prometheus series at each timestamp."""
    points: dict[int, float] = {}

    for result in series:
        for value in result.get("values", []):
            if not isinstance(value, list) or len(value) < 2:
                continue
            try:
                ts = int(float(value[0]))
                metric_value = float(value[1])
            except (TypeError, ValueError):
                continue
            points[ts] = points.get(ts, 0.0) + metric_value

    return [{"ts": ts, "value": points[ts]} for ts in sorted(points)]


async def get_service_metrics(name: str, lookback: str = "1h", step: str = "1m") -> dict:
    """Return dashboard metric timeseries for one service."""
    container = _CONTAINER_NAME.get(name, name)
    metrics = [
        (
            "cpu",
            "CPU usage",
            "cores",
            f'sum(rate(container_cpu_usage_seconds_total{{namespace="microservices", container="{container}"}}[5m]))',
        ),
        (
            "memory",
            "Memory",
            "bytes",
            f'container_memory_working_set_bytes{{namespace="microservices", container="{container}"}}',
        ),
        (
            "restarts",
            "Restarts",
            "count",
            f'kube_pod_container_status_restarts_total{{namespace="microservices", container="{container}"}}',
        ),
        (
            "rx",
            "Network RX",
            "bytes/s",
            f'sum(rate(container_network_receive_bytes_total{{namespace="microservices", container="{container}"}}[5m]))',
        ),
        (
            "tx",
            "Network TX",
            "bytes/s",
            f'sum(rate(container_network_transmit_bytes_total{{namespace="microservices", container="{container}"}}[5m]))',
        ),
    ]

    result = []
    for key, label, unit, promql in metrics:
        try:
            series = await query_range(promql, lookback=lookback, step=step)
            values = _merge_series(series)
        except Exception as exc:  # noqa: BLE001 — telemetry must not break the admin UI
            logger.warning("metric query failed for %s/%s: %s", name, key, exc)
            values = []

        result.append({"key": key, "label": label, "unit": unit, "values": values})

    return {"name": name, "metrics": result}
