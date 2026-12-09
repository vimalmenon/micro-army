"""Historical service health — 24h up/down timeline from Prometheus, restarts + errors."""

import logging

from loki_client import query_logs
from prometheus_api import query, query_range

logger = logging.getLogger(__name__)

_ERROR_FILTER = r'|~ "(?i)error|failed|crash|panic|exception|traceback"'

# The container/app label differs from the display name for a few services.
_CONTAINER_NAME = {"pythia": "pythia-api"}


def parse_timeline(series: list[dict]) -> list[dict]:
    """Merge Prometheus ``up`` range series into sorted ``{ts, up}`` points.

    ``up`` is 1 when any replica of the service was up at that instant, else 0.
    """
    points: dict[int, int] = {}
    for result in series:
        for value in result.get("values", []):
            if not isinstance(value, list) or len(value) < 2:
                continue
            try:
                ts = int(float(value[0]))
                up = 1 if float(value[1]) > 0 else 0
            except (TypeError, ValueError):
                continue
            points[ts] = max(points.get(ts, 0), up)
    return [{"ts": ts, "up": points[ts]} for ts in sorted(points)]


async def get_service_history(name: str) -> dict:
    """Return 24h health history for one service; fail-soft when telemetry is down."""
    empty = {"name": name, "timeline": [], "restarts": 0, "errors": 0}
    container = _CONTAINER_NAME.get(name, name)

    try:
        timeline = await query_range(
            f'up{{namespace="microservices", service="{name}"}}',
            lookback="24h",
            step="5m",
        )
        restart_series = await query(
            "sum(increase(kube_pod_container_status_restarts_total"
            f'{{namespace="microservices", container="{container}"}}[24h]))'
        )
        error_lines = await query_logs(
            f'{{namespace="microservices", app="{container}"}} {_ERROR_FILTER}',
            limit=1000,
        )
    except Exception as exc:  # noqa: BLE001 — telemetry must not break the admin UI
        logger.warning("service history failed for %s: %s", name, exc)
        return empty

    restarts = 0.0
    for result in restart_series:
        value = result.get("value", [])
        if isinstance(value, list) and len(value) >= 2:
            try:
                restarts += float(value[1])
            except (TypeError, ValueError):
                continue

    return {
        "name": name,
        "timeline": parse_timeline(timeline),
        "restarts": max(0, int(round(restarts))),
        "errors": len(error_lines),
    }
