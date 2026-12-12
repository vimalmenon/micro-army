"""Anomaly scan — tie Prometheus baselines, detection, and explanation together."""

import logging
from datetime import datetime, timezone

from anomalies import CHECK_DEFS, is_anomalous, service_from_labels
from anomaly_explainer import explain, grafana_explore_url, loki_explore_url
from athena_client import UpstreamError
from baseline import summarize
from config import settings
from loki_client import query_logs
from prometheus_api import query, query_range
from sophia_models import Anomaly

logger = logging.getLogger(__name__)

_ERROR_FILTER = r'|~ "(?i)error|failed|crash|panic|exception|traceback"'


def _labels_key(metric: dict) -> tuple:
    return tuple(sorted(metric.items()))


def _service_logql(service: str) -> str:
    return f'{{namespace="microservices", app="{service}"}} {_ERROR_FILTER}'


async def run_scan() -> list[Anomaly]:
    """Run every check; fail-soft per check so one bad upstream never 500s the feed."""
    anomalies: list[Anomaly] = []
    for check in CHECK_DEFS:
        try:
            anomalies.extend(await _scan_check(check))
        except UpstreamError as exc:
            logger.warning("anomaly check %s failed: %s", check["name"], exc)
        except Exception as exc:  # noqa: BLE001 — fail-soft per check
            logger.warning("anomaly check %s errored: %s", check["name"], exc)
    return anomalies


async def _scan_check(check: dict) -> list[Anomaly]:
    promql = check["promql"]
    history = await query_range(
        promql, settings.baseline_lookback, settings.baseline_step
    )
    current = await query(promql)

    # Baseline per series (keyed by full label set) over the lookback window.
    baselines: dict[tuple, tuple[float, float, int]] = {}
    for series in history:
        values: list[float] = []
        for _, v in series.get("values", []):
            try:
                values.append(float(v))
            except (TypeError, ValueError):
                continue
        baselines[_labels_key(series.get("metric", {}))] = summarize(values)

    out: list[Anomaly] = []
    for series in current:
        metric = series.get("metric", {})
        key = _labels_key(metric)
        if key not in baselines:
            continue
        mean, stddev, _n = baselines[key]
        raw = series.get("value", [0, "0"])[1]
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        if not is_anomalous(value, mean, stddev, settings.z_threshold):
            continue
        out.append(
            await _build_anomaly(
                check, service_from_labels(metric), value, mean, stddev, promql
            )
        )
    return out


async def _build_anomaly(
    check: dict, service: str, value: float, mean: float, stddev: float, promql: str
) -> Anomaly:
    value_str = f"{value:.3g}"
    baseline_str = f"mean {mean:.3g} ± {stddev:.3g}"
    logql = _service_logql(service)
    try:
        log_lines = await query_logs(logql, 20)
    except Exception as exc:  # noqa: BLE001 — logs are optional enrichment; fail-soft
        logger.error(
            "anomaly_scan: query_logs failed for %s, skipping logs: %s", service, exc
        )
        log_lines = []
    try:
        cause = await explain(
            service, check["name"], value_str, baseline_str, log_lines
        )
    except Exception as exc:  # noqa: BLE001 — cause is optional enrichment; fail-soft
        logger.error(
            "anomaly_scan: explain failed for %s/%s, using placeholder cause: %s",
            service,
            check["name"],
            exc,
        )
        cause = "Could not generate a probable cause (LLM unavailable)."
    return Anomaly(
        service=service,
        metric=check["name"],
        value=value_str,
        baseline=baseline_str,
        severity=check["severity"],
        cause=cause,
        grafana_url=grafana_explore_url(promql),
        loki_url=loki_explore_url(logql),
        observed_at=datetime.now(timezone.utc).isoformat(),
    )
