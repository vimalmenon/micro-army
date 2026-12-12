from health_metrics import (
    CRITICAL,
    HEALTHY,
    WARNING,
    _fraction_down,
    _p95_latency,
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


def test_fraction_down():
    dependencies = [
        {"status": "up"},
        {"status": "down"},
        {"status": "error"},
        {"status": "up"},
    ]

    assert _fraction_down(dependencies) == 0.5
    assert _fraction_down([]) == 0.0


def test_p95_latency():
    dependencies = [{"latency_ms": None}, {"latency_ms": None}]
    assert _p95_latency(dependencies) is None

    dependencies = [{"latency_ms": value} for value in range(10, 101, 10)]
    # ceil(0.95 * 10) - 1 selects the final value, 100.
    assert _p95_latency(dependencies) == 100


def test_build_health_metrics_all_up():
    dependencies = [{"status": "up", "latency_ms": 100.0} for _ in range(6)]

    metrics = build_health_metrics(dependencies, uptime_seconds=600)

    assert [metric.key for metric in metrics] == ["uptime", "error_rate", "latency"]
    assert [metric.status for metric in metrics] == [HEALTHY, HEALTHY, HEALTHY]


def test_build_health_metrics_most_dependencies_down():
    dependencies = [
        {"status": "down", "latency_ms": None},
        {"status": "down", "latency_ms": None},
        {"status": "down", "latency_ms": None},
        {"status": "down", "latency_ms": None},
        {"status": "down", "latency_ms": None},
        {"status": "up", "latency_ms": 2500.0},
    ]

    metrics = build_health_metrics(dependencies, uptime_seconds=600)

    metrics_by_key = {metric.key: metric for metric in metrics}
    assert metrics_by_key["error_rate"].status == CRITICAL
    assert metrics_by_key["latency"].status == CRITICAL
