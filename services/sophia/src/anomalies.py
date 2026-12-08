"""Anomaly detection — compare a current value to a baseline, flag outliers."""

CHECK_DEFS = [
    {
        "name": "restart_spike",
        "severity": "critical",
        "promql": 'rate(kube_pod_container_status_restarts_total{namespace="microservices"}[1h])',
    },
    {
        "name": "cpu_saturation",
        "severity": "warning",
        "promql": 'rate(container_cpu_usage_seconds_total{namespace="microservices"}[5m])',
    },
    {
        "name": "memory_pressure",
        "severity": "warning",
        "promql": 'container_memory_working_set_bytes{namespace="microservices"}',
    },
]


def is_anomalous(current: float, mean: float, stddev: float, z_threshold: float = 2.5) -> bool:
    """Return True when `current` deviates from the baseline by >= z_threshold stddevs.

    A flat baseline (stddev 0) still flags a positive value above the flat mean —
    e.g. a pod's first restart against a zero-restart baseline is a spike.
    """
    if current <= 0:
        return False
    if stddev <= 0:
        return current > mean
    return abs(current - mean) / stddev >= z_threshold


def service_from_labels(metric: dict) -> str:
    """Derive a service name from a metric's labels (prefer `container`, else `pod`)."""
    container = metric.get("container")
    if container:
        return container
    pod = metric.get("pod") or ""
    # pod names are <deployment>-<rs-hash>-<id>; strip the trailing hash + id.
    return pod.rsplit("-", 2)[0] or "unknown"
