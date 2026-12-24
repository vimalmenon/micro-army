"""Prometheus-backed metrics for the admin dashboard."""

import logging
import math
import re
import time
from datetime import datetime, timezone
from typing import Any

from clio_client import query_items
from portfolio import get_portfolio
from prometheus_api import query, query_range
from service_history import _CONTAINER_NAME

logger = logging.getLogger(__name__)

TELEMETRY_FRESH = "fresh"
TELEMETRY_STALE = "stale"
TELEMETRY_NO_DATA = "no_data"

_ANALYTICS_SCOPE_CONTEXT: dict | None = None
_ANALYTICS_SCOPE_GENERATION = 0


async def refresh_scope_context(event: dict) -> dict:
    """Refresh/invalidate analytics scope context on a scope-change event (COM-822)."""
    global _ANALYTICS_SCOPE_CONTEXT, _ANALYTICS_SCOPE_GENERATION
    scope = event.get("scope") if isinstance(event.get("scope"), dict) else {}
    _ANALYTICS_SCOPE_GENERATION += 1
    _ANALYTICS_SCOPE_CONTEXT = {
        "target": "analytics",
        "status": "refreshed",
        "event_id": str(event.get("id") or ""),
        "profile": str(event.get("profile") or ""),
        "scope_version": int(event.get("version") or 0),
        "action": str(event.get("action") or ""),
        "scope_text": str(scope.get("scope_text") or ""),
        "in_scope": [str(item) for item in (scope.get("in_scope") or [])],
        "out_of_scope": [str(item) for item in (scope.get("out_of_scope") or [])],
        "refreshed_at": datetime.now(timezone.utc).isoformat(),
        "generation": _ANALYTICS_SCOPE_GENERATION,
    }
    return dict(_ANALYTICS_SCOPE_CONTEXT)


def get_scope_context() -> dict | None:
    """Return the analytics scope context last refreshed by a scope event."""
    return (
        dict(_ANALYTICS_SCOPE_CONTEXT) if _ANALYTICS_SCOPE_CONTEXT is not None else None
    )


def get_scope_generation() -> int:
    return _ANALYTICS_SCOPE_GENERATION


def clear_scope_context() -> None:
    global _ANALYTICS_SCOPE_CONTEXT, _ANALYTICS_SCOPE_GENERATION
    _ANALYTICS_SCOPE_CONTEXT = None
    _ANALYTICS_SCOPE_GENERATION = 0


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


ANALYTICS_LEADS_APP = "CA#Lead"
RESPONSE_TIME_PROMQL = (
    "histogram_quantile(0.95, sum(rate("
    'http_request_duration_seconds_bucket{namespace="microservices", service="hestia"}[5m])) by (le))'
)
# Backwards-compatible alias for existing callers.
PYTHIA_LATENCY_PROMQL = RESPONSE_TIME_PROMQL
PORTFOLIO_VALUE_PROMQL = (
    'sum(hestia_portfolio_value{namespace="microservices", service="hestia"})'
)


def _analytics_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def aggregate_leads_per_month(leads: list[dict]) -> list[dict]:
    counts: dict[str, int] = {}
    for lead in leads:
        if not isinstance(lead, dict):
            continue
        value = lead.get("seen_at") or lead.get("created_at")
        if isinstance(value, str) and re.match(r"[0-9]{4}-[0-9]{2}", value):
            month = value[:7]
            counts[month] = counts.get(month, 0) + 1
    return [{"month": month, "count": counts[month]} for month in sorted(counts)]


def _parse_analytics_timestamp(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    try:
        timestamp = datetime.fromisoformat(value)
    except ValueError:
        return None
    return timestamp if timestamp.tzinfo else timestamp.replace(tzinfo=timezone.utc)


def average_lead_response_hours(leads: list[dict]) -> float | None:
    deltas = []
    for lead in leads:
        if not isinstance(lead, dict):
            continue
        seen_at = _parse_analytics_timestamp(lead.get("seen_at"))
        history = lead.get("history")
        if seen_at is None or not isinstance(history, list):
            continue

        earliest = None
        for entry in history:
            if not isinstance(entry, dict) or entry.get("state") != "contacted":
                continue
            contacted_at = _parse_analytics_timestamp(entry.get("at"))
            if contacted_at is not None and (
                earliest is None or contacted_at < earliest
            ):
                earliest = contacted_at
        if earliest is not None and earliest >= seen_at:
            deltas.append((earliest - seen_at).total_seconds() / 3600)
    return round(sum(deltas) / len(deltas), 2) if deltas else None


def _parse_prometheus_scalar(series: list[dict]) -> float | None:
    if not series or not isinstance(series[0], dict):
        return None
    value = series[0].get("value")
    if not isinstance(value, list) or len(value) < 2:
        return None
    try:
        scalar = float(value[1])
    except (TypeError, ValueError):
        return None
    return scalar if math.isfinite(scalar) else None


async def build_analytics() -> dict[str, Any]:
    """Aggregate Hestia business analytics from Clio, Prometheus, and the portfolio.

    Return ``leads_per_month`` from Clio, ``response_time`` as Prometheus p95
    Hestia latency in milliseconds, and ``portfolio_value``. Missing or failed
    upstream data falls back to an empty lead series or ``None``.
    """
    degraded: list[str] = []
    leads: list[dict] = []
    try:
        leads = await query_items(ANALYTICS_LEADS_APP)
    except Exception as exc:
        logger.error("analytics leads query failed: %s", exc, exc_info=True)
        degraded.append("leads")
    leads_per_month = aggregate_leads_per_month(leads)
    lead_response_time_hours = average_lead_response_hours(leads)

    response_time_ms: float | None = None
    try:
        series = await query(RESPONSE_TIME_PROMQL)
        seconds = _parse_prometheus_scalar(series)
        if seconds is not None:
            response_time_ms = round(seconds * 1000, 2)
    except Exception as exc:
        logger.error("analytics response-time query failed: %s", exc, exc_info=True)
        degraded.append("response_time")

    portfolio_value: float | None = None
    portfolio_currency = "EUR"
    try:
        portfolio = await get_portfolio()
        if isinstance(portfolio, dict):
            raw_value = portfolio.get("total_value")
            portfolio_currency = str(portfolio.get("currency") or "EUR")
        else:
            raw_value = getattr(portfolio, "total_value", None)
            portfolio_currency = str(getattr(portfolio, "currency", None) or "EUR")
        if raw_value is not None:
            portfolio_value = round(float(raw_value), 2)
    except Exception as exc:
        logger.error("analytics portfolio fetch failed: %s", exc, exc_info=True)
        degraded.append("portfolio")
    else:
        if raw_value is None:
            try:
                portfolio_series = await query(PORTFOLIO_VALUE_PROMQL)
                portfolio_metric = _parse_prometheus_scalar(portfolio_series)
                if portfolio_metric is not None:
                    portfolio_value = round(portfolio_metric, 2)
            except Exception as exc:
                logger.error(
                    "analytics portfolio value query failed: %s", exc, exc_info=True
                )
                degraded.append("portfolio")

    return {
        "leads_per_month": leads_per_month,
        "response_time": response_time_ms,
        "response_time_ms": response_time_ms,
        "lead_response_time_hours": lead_response_time_hours,
        "portfolio_value": portfolio_value,
        "portfolio_currency": portfolio_currency,
        "generated_at": _analytics_now(),
        "degraded": degraded,
    }
