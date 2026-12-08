"""Tests for anomalies.py (detector + label mapping)."""

from anomalies import is_anomalous, service_from_labels


def test_is_anomalous_true():
    assert is_anomalous(10.0, 1.0, 1.0) is True


def test_is_anomalous_false():
    assert is_anomalous(1.1, 1.0, 1.0) is False


def test_is_anomalous_no_baseline():
    assert is_anomalous(5.0, 5.0, 0.0) is False


def test_is_anomalous_flat_baseline_spike():
    # zero-restart baseline + a restart -> flagged
    assert is_anomalous(3.0, 0.0, 0.0) is True


def test_is_anomalous_flat_baseline_no_deviation():
    assert is_anomalous(0.0, 0.0, 0.0) is False


def test_is_anomalous_flat_baseline_small_increase_ignored():
    # tiny jitter (0.7%) on a flat baseline -> not flagged
    assert is_anomalous(4.49e-06, 4.46e-06, 0.0) is False


def test_is_anomalous_flat_baseline_large_increase_flagged():
    # 100% increase on a flat baseline -> flagged
    assert is_anomalous(1.0, 0.5, 0.0) is True


def test_is_anomalous_zero_current():
    assert is_anomalous(0.0, 1.0, 1.0) is False


def test_service_from_labels_pod():
    assert service_from_labels({"pod": "sophia-577cc9878d-pdq6m"}) == "sophia"


def test_service_from_labels_container():
    assert service_from_labels({"container": "pythia-api"}) == "pythia-api"


def test_service_from_labels_empty():
    assert service_from_labels({}) == "unknown"
