"""Acceptance tests for COM-750 synthetic health probes end-to-end wiring."""

import asyncio
import logging
from unittest.mock import AsyncMock, MagicMock, patch

import health_probe_runner as hpr
import httpx
from health_probe_models import DependencyProbe, HealthProbeConfig
from shared.health import CheckStatus, HealthStatus


def _client(response=None, exc=None):
    mock_client = MagicMock()
    mock_client.__aenter__.return_value = mock_client
    mock_client.get = AsyncMock(return_value=response, side_effect=exc)
    return mock_client


def _config(*probes):
    return HealthProbeConfig(dependencies=list(probes))


def test_metrics_endpoint_exposes_reachability_latency_and_status(client):
    response = MagicMock(status_code=200, is_success=True)
    config = _config(
        DependencyProbe(name="clio", url="http://clio/health"),
        DependencyProbe(name="loki", url="http://loki/ready", critical=False),
    )
    with patch("health_probe_runner.httpx.AsyncClient", return_value=_client(response)):
        asyncio.run(hpr.run_probes(config))

    metrics = client.get("/metrics")
    assert metrics.status_code == 200
    text = metrics.text
    assert 'health_probe_up{dependency="clio"} 1.0' in text
    assert 'health_probe_up{dependency="loki"} 1.0' in text
    assert 'health_probe_latency_seconds{dependency="clio"}' in text
    assert 'health_probe_latency_seconds{dependency="loki"}' in text
    assert "health_probe_status" in text
    assert hpr.PROBE_STATUS._value.get() == 0.0


def test_metric_names_match_configured_alert_contract():
    assert hpr.PROBE_UP._name == "health_probe_up"
    assert hpr.PROBE_LATENCY_SECONDS._name == "health_probe_latency_seconds"
    assert hpr.PROBE_STATUS._name == "health_probe_status"


def test_unreachable_dependency_sets_up_zero_and_emits_transition(caplog):
    hpr._last_status = HealthStatus.OK
    hpr.PROBE_UP.labels(dependency="clio").set(1.0)
    hpr.PROBE_LATENCY_SECONDS.labels(dependency="clio").set(0.01)
    config = _config(
        DependencyProbe(name="clio", url="http://clio/health", critical=True)
    )
    with (
        caplog.at_level(logging.INFO, logger="health_probe_runner"),
        patch(
            "health_probe_runner.httpx.AsyncClient",
            return_value=_client(exc=httpx.TimeoutException("timed out")),
        ),
    ):
        results = asyncio.run(hpr.run_probes(config))

    assert results[0].status == CheckStatus.FAIL
    assert results[0].failure_state == "timeout"
    assert hpr.PROBE_UP.labels(dependency="clio")._value.get() == 0.0
    assert hpr.PROBE_STATUS._value.get() == 2.0
    assert "Health probe status changed: ok -> unavailable" in caplog.text
    assert hpr.snapshot_probe_results()["status"] == "unavailable"


def test_recovery_transition_logged_and_probe_status_returns_ok(caplog):
    hpr._last_status = HealthStatus.UNAVAILABLE
    config = _config(
        DependencyProbe(name="clio", url="http://clio/health", critical=True)
    )
    response = MagicMock(status_code=200, is_success=True)
    with (
        caplog.at_level(logging.INFO, logger="health_probe_runner"),
        patch("health_probe_runner.httpx.AsyncClient", return_value=_client(response)),
    ):
        asyncio.run(hpr.run_probes(config))

    assert hpr.PROBE_UP.labels(dependency="clio")._value.get() == 1.0
    assert hpr.PROBE_STATUS._value.get() == 0.0
    assert "Health probe status changed: unavailable -> ok" in caplog.text


def test_health_probe_route_surfaces_failure_state_and_requires_admin(
    client, admin_headers, _cognito_configured
):
    hpr._last_status = HealthStatus.OK
    config = _config(
        DependencyProbe(
            name="loki",
            url="http://loki/ready",
            critical=False,
        )
    )
    with patch(
        "health_probe_runner.httpx.AsyncClient",
        return_value=_client(exc=httpx.TimeoutException("timed out")),
    ):
        asyncio.run(hpr.run_probes(config))

    response = client.get("/api/v1/health-probes", headers=admin_headers)
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "degraded"
    assert payload["probes"][0]["name"] == "loki"
    assert payload["probes"][0]["status"] == "fail"
    assert payload["probes"][0]["failure_state"] == "timeout"
    assert payload["probes"][0]["error"] == "timed out"

    assert client.get("/api/v1/health-probes").status_code in (401, 403)


def test_invalid_probe_config_is_logged_surfaced_and_runner_survives(
    client, admin_headers, caplog
):
    config = _config(
        DependencyProbe(name="broken", url=" "),
        DependencyProbe(name="unsupported", url="tcp://db:5432", kind="tcp"),
    )
    with caplog.at_level(logging.ERROR, logger="health_probe_runner"):
        results = asyncio.run(hpr.run_probes(config))

    assert [result.failure_state for result in results] == [
        "invalid_config",
        "invalid_config",
    ]
    assert "Health probe invalid config: broken" in caplog.text
    assert "unsupported kind 'tcp'" in caplog.text
    response = client.get("/api/v1/health-probes", headers=admin_headers)
    assert response.status_code == 200
    probes = {item["name"]: item for item in response.json()["probes"]}
    assert probes["broken"]["failure_state"] == "invalid_config"
    assert probes["unsupported"]["failure_state"] == "invalid_config"
    assert hpr.PROBE_STATUS._value.get() == 2.0


def test_run_probes_never_raises_for_probe_timeouts():
    config = _config(
        DependencyProbe(name="clio", url="http://clio/health"),
        DependencyProbe(name="pythia", url="http://pythia/health", critical=False),
    )
    with patch(
        "health_probe_runner.httpx.AsyncClient",
        return_value=_client(exc=httpx.ConnectTimeout("connect timed out")),
    ):
        results = asyncio.run(hpr.run_probes(config))

    assert len(results) == 2
    assert all(result.status == CheckStatus.FAIL for result in results)
    assert all(result.failure_state == "timeout" for result in results)


def test_build_default_config_uses_interval_setting():
    from config import settings

    config = hpr.build_default_config()
    assert config.interval_seconds == settings.health_probe_interval_seconds
    assert config.service == "hestia"
