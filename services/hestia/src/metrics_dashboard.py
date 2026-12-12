"""Prometheus-backed metrics for the admin dashboard."""

import logging
import time

from prometheus_api import query_range
from service_history import _CONTAINER_NAME

logger = logging.getLogger(__name__)

TELEMETRY_FRESH = "fresh"
TELEMETRY_STALE = "stale"
TELEMETRY_NO_DATA = "no_data"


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


def classify_telemetry(values, now_ts, stale_after_s):
    """Classify a series' telemetry as 'no_data', 'stale', or 'fresh'.

    Distinguishes an absent/stale feed from a genuinely-healthy one:
    - 'no_data' -> no samples in the window (collector/scrape gap)
    - 'stale' -> samples exist but the latest is older than stale_after_s
    - 'fresh' -> latest sample is within stale_after_s
    """
    if not values:
        return TELEMETRY_NO_DATA, None

    last_ts = max(value["ts"] for value in values)
    if now_ts - last_ts > stale_after_s:
        return TELEMETRY_STALE, last_ts
    return TELEMETRY_FRESH, last_ts


async def get_service_metrics(
    name: str, lookback: str = "1h", step: str = "1m"
) -> dict:
    """Return dashboard metric timeseries for one service.

    A query failure yields 'no_data' telemetry for that metric.
    """

    def _step_seconds(step_value: str) -> int:
        units = {"s": 1, "m": 60, "h": 3600, "d": 86400}
        return (
            int(step_value[:-1]) * units.get(step_value[-1], 60)
            if step_value[:-1].isdigit()
            else 60
        )

    container = _CONTAINER_NAME.get(name, name)
    stale_after_s = max(_step_seconds(step) * 5, 300)
    now_ts = int(time.time())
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
            f'sum(rate(container_network_receive_bytes_total{{namespace="microservices", pod=~"{container}-.*"}}[5m]))',
        ),
        (
            "tx",
            "Network TX",
            "bytes/s",
            f'sum(rate(container_network_transmit_bytes_total{{namespace="microservices", pod=~"{container}-.*"}}[5m]))',
        ),
    ]

    result = []
    series_states = {}
    last_sample_ts = None
    for key, label, unit, promql in metrics:
        try:
            series = await query_range(promql, lookback=lookback, step=step)
            values = _merge_series(series)
        except Exception as exc:  # noqa: BLE001 — telemetry must not break the admin UI
            logger.warning("metric query failed for %s/%s: %s", name, key, exc)
            values = []

        state, last_ts = classify_telemetry(values, now_ts, stale_after_s)
        series_states[key] = state
        if last_ts is not None:
            last_sample_ts = max(last_sample_ts or last_ts, last_ts)

        result.append(
            {
                "key": key,
                "label": label,
                "unit": unit,
                "values": values,
                "point_count": len(values),
                "last_ts": last_ts,
                "state": state,
            }
        )

    _RANK = {
        TELEMETRY_FRESH: 0,
        TELEMETRY_STALE: 1,
        TELEMETRY_NO_DATA: 2,
    }
    service_state = max(
        series_states.values(),
        key=_RANK.get,
        default=TELEMETRY_NO_DATA,
    )

    return {
        "name": name,
        "metrics": result,
        "telemetry": {
            "state": service_state,
            "stale_after_s": stale_after_s,
            "last_sample_ts": last_sample_ts,
            "now_ts": now_ts,
            "series": series_states,
        },
    }
