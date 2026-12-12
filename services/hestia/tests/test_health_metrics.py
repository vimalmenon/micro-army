from health_metrics import (
    CRITICAL,
    HEALTHY,
    WARNING,
    build_health_metrics,
    classify,
)


def test_classify_none_value_is_healthy():
    assert classify(None, 1.0, 2.0, "higher_is_worse") == HEALTHY


def test_classify_higher_is_worse_boundaries():
    assert classify(4.9, 5.0, 10.0, "higher_is_worse") == HEALTHY
    assert classify(5.0, 5.0, 10.0, "higher_is_worse") == WARNING
    assert classify(10.0, 5.0, 10.0, "higher_is_worse") == CRITICAL


def test_classify_lower_is_worse_boundaries():
    assert classify(10.1, 10.0, 5.0, "lower_is_worse") == HEALTHY
    assert classify(10.0, 10.0, 5.0, "lower_is_worse") == WARNING
    assert classify(5.0, 10.0, 5.0, "lower_is_worse") == CRITICAL


def test_classify_skips_none_threshold():
    assert classify(10.0, None, 20.0, "higher_is_worse") == HEALTHY
    assert classify(10.0, 20.0, None, "higher_is_worse") == HEALTHY


def test_build_health_metrics_all_healthy():
    metrics = build_health_metrics(
        uptime_seconds=600,
        error_rate=0.0,
        latency_ms=100.0,
    )

    assert [metric.key for metric in metrics] == ["uptime", "error_rate", "latency"]
    assert [metric.status for metric in metrics] == [HEALTHY, HEALTHY, HEALTHY]


def test_build_health_metrics_error_rate_critical():
    metrics = build_health_metrics(
        uptime_seconds=600,
        error_rate=0.6,
        latency_ms=100.0,
    )

    metrics_by_key = {metric.key: metric for metric in metrics}
    assert metrics_by_key["error_rate"].status == CRITICAL


def test_build_health_metrics_latency_critical():
    metrics = build_health_metrics(
        uptime_seconds=600,
        error_rate=0.0,
        latency_ms=2500.0,
    )

    metrics_by_key = {metric.key: metric for metric in metrics}
    assert metrics_by_key["latency"].status == CRITICAL


def test_build_health_metrics_uptime_warning():
    metrics = build_health_metrics(
        uptime_seconds=100,
        error_rate=0.0,
        latency_ms=100.0,
    )

    metrics_by_key = {metric.key: metric for metric in metrics}
    assert metrics_by_key["uptime"].status == WARNING


def test_build_health_metrics_none_values_are_healthy():
    metrics = build_health_metrics(
        uptime_seconds=600,
        error_rate=None,
        latency_ms=None,
    )

    metrics_by_key = {metric.key: metric for metric in metrics}
    assert metrics_by_key["error_rate"].status == HEALTHY
    assert metrics_by_key["latency"].status == HEALTHY
