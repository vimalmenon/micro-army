import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
from health_probe_models import DependencyProbe, HealthProbeConfig, ProbeResult
from health_probe_runner import (
    PROBE_STATUS,
    PROBE_UP,
    _aggregate_status,
    build_default_config,
    load_probe_config,
    run_probes,
    snapshot_probe_results,
    start_probe_runner,
    stop_probe_runner,
)

from shared.health import CheckStatus, HealthStatus


def _mock_client():
    mock_client = MagicMock()
    mock_client.__aenter__.return_value = mock_client
    return mock_client


def test_aggregate_status_is_ok_when_all_results_succeed() -> None:
    results = [
        ProbeResult(name="clio", status=CheckStatus.OK),
        ProbeResult(name="loki", status=CheckStatus.OK),
    ]

    assert _aggregate_status(results, {"clio", "loki"}) == HealthStatus.OK


def test_aggregate_status_is_degraded_for_non_critical_failure() -> None:
    results = [
        ProbeResult(name="clio", status=CheckStatus.OK),
        ProbeResult(name="loki", status=CheckStatus.FAIL),
    ]

    assert _aggregate_status(results, {"clio"}) == HealthStatus.DEGRADED


def test_aggregate_status_is_unavailable_for_critical_failure() -> None:
    results = [
        ProbeResult(name="clio", status=CheckStatus.FAIL),
        ProbeResult(name="loki", status=CheckStatus.OK),
    ]

    assert _aggregate_status(results, {"clio"}) == HealthStatus.UNAVAILABLE


def test_build_default_config_has_six_dependencies():
    config = build_default_config()

    assert [probe.name for probe in config.dependencies] == [
        "clio",
        "pythia",
        "athena",
        "hermes",
        "prometheus",
        "loki",
    ]


def test_run_probes_success_updates_metrics():
    response = MagicMock(status_code=200, is_success=True)
    mock_client = _mock_client()
    mock_client.get = AsyncMock(return_value=response)
    config = HealthProbeConfig(
        dependencies=[
            DependencyProbe(name="clio", url="http://clio/health"),
            DependencyProbe(name="loki", url="http://loki/ready"),
        ]
    )

    with patch("health_probe_runner.httpx.AsyncClient", return_value=mock_client):
        results = asyncio.run(run_probes(config))

    assert all(result.status == CheckStatus.OK for result in results)
    assert all(result.latency_ms is not None for result in results)
    assert PROBE_UP.labels(dependency="clio")._value.get() == 1.0
    assert PROBE_UP.labels(dependency="loki")._value.get() == 1.0


def test_run_probes_sets_ok_status_metric():
    response = MagicMock(status_code=200, is_success=True)
    mock_client = _mock_client()
    mock_client.get = AsyncMock(return_value=response)
    config = HealthProbeConfig(
        dependencies=[DependencyProbe(name="clio", url="http://clio/health")]
    )

    with patch("health_probe_runner.httpx.AsyncClient", return_value=mock_client):
        asyncio.run(run_probes(config))

    assert PROBE_STATUS._value.get() == 0.0


def test_run_probes_sets_degraded_status_for_non_critical_failure():
    response = MagicMock(status_code=500, is_success=False)
    mock_client = _mock_client()
    mock_client.get = AsyncMock(return_value=response)
    config = HealthProbeConfig(
        dependencies=[
            DependencyProbe(
                name="optional",
                url="http://optional/health",
                critical=False,
            )
        ]
    )

    with patch("health_probe_runner.httpx.AsyncClient", return_value=mock_client):
        asyncio.run(run_probes(config))

    assert PROBE_STATUS._value.get() == 1.0


def test_run_probes_timeout_is_fail_soft():
    mock_client = _mock_client()
    mock_client.get = AsyncMock(side_effect=httpx.TimeoutException("timed out"))
    config = HealthProbeConfig(
        dependencies=[DependencyProbe(name="clio", url="http://clio/health")]
    )

    with patch("health_probe_runner.httpx.AsyncClient", return_value=mock_client):
        results = asyncio.run(run_probes(config))

    assert results[0].status == CheckStatus.FAIL
    assert results[0].error == "timed out"
    assert results[0].failure_state == "timeout"


def test_run_probes_empty_url_is_invalid_config():
    response = MagicMock(status_code=200, is_success=True)
    mock_client = _mock_client()
    mock_client.get = AsyncMock(return_value=response)
    config = HealthProbeConfig(
        dependencies=[
            DependencyProbe(name="empty", url=""),
            DependencyProbe(name="valid", url="http://valid/health"),
        ]
    )

    with patch("health_probe_runner.httpx.AsyncClient", return_value=mock_client):
        results = asyncio.run(run_probes(config))

    assert len(results) == 2
    empty_result = next(result for result in results if result.name == "empty")
    valid_result = next(result for result in results if result.name == "valid")
    assert empty_result.status == CheckStatus.FAIL
    assert empty_result.failure_state == "invalid_config"
    assert empty_result.error == "invalid config: empty URL"
    assert valid_result.status == CheckStatus.OK


def test_run_probes_unsupported_kind_is_invalid_config():
    response = MagicMock(status_code=200, is_success=True)
    mock_client = _mock_client()
    mock_client.get = AsyncMock(return_value=response)
    config = HealthProbeConfig(
        dependencies=[DependencyProbe(name="tcp", url="tcp://x:123", kind="tcp")]
    )

    with patch("health_probe_runner.httpx.AsyncClient", return_value=mock_client):
        results = asyncio.run(run_probes(config))

    assert results[0].failure_state == "invalid_config"
    assert "unsupported kind 'tcp'" in results[0].error


def test_run_probes_http_error_is_fail():
    response = MagicMock(status_code=500, is_success=False)
    mock_client = _mock_client()
    mock_client.get = AsyncMock(return_value=response)
    config = HealthProbeConfig(
        dependencies=[DependencyProbe(name="clio", url="http://clio/health")]
    )

    with patch("health_probe_runner.httpx.AsyncClient", return_value=mock_client):
        results = asyncio.run(run_probes(config))

    assert results[0].status == CheckStatus.FAIL
    assert results[0].error == "HTTP 500"
    assert results[0].failure_state == "error"


def test_run_probes_generic_exception_is_fail():
    mock_client = _mock_client()
    mock_client.get = AsyncMock(side_effect=RuntimeError("boom"))
    config = HealthProbeConfig(
        dependencies=[DependencyProbe(name="clio", url="http://clio/health")]
    )

    with patch("health_probe_runner.httpx.AsyncClient", return_value=mock_client):
        results = asyncio.run(run_probes(config))

    assert results[0].status == CheckStatus.FAIL
    assert "boom" in results[0].error
    assert results[0].failure_state == "error"


def test_snapshot_probe_results():
    response = MagicMock(status_code=200, is_success=True)
    mock_client = _mock_client()
    mock_client.get = AsyncMock(return_value=response)
    config = HealthProbeConfig(
        dependencies=[DependencyProbe(name="clio", url="http://clio/health")]
    )

    with patch("health_probe_runner.httpx.AsyncClient", return_value=mock_client):
        asyncio.run(run_probes(config))

    snapshot = snapshot_probe_results()

    assert snapshot["status"]
    assert isinstance(snapshot["probes"], list)
    assert len(snapshot["probes"]) == 1
    assert snapshot["probes"][0]["name"] == "clio"
    assert snapshot["probes"][0]["failure_state"] is None


def test_run_probes_coerces_raised_exception():
    config = HealthProbeConfig(
        dependencies=[DependencyProbe(name="clio", url="http://clio/health")]
    )

    with patch(
        "health_probe_runner._probe_dependency",
        new=AsyncMock(side_effect=RuntimeError("inner boom")),
    ):
        results = asyncio.run(run_probes(config))

    assert results[0].status == CheckStatus.FAIL
    assert "inner boom" in results[0].error


def test_load_probe_config_falls_back_when_missing_or_raises():
    with patch("health_probe_runner.get_item", new=AsyncMock(return_value=None)):
        assert len(asyncio.run(load_probe_config()).dependencies) == 6
    with patch(
        "health_probe_runner.get_item",
        new=AsyncMock(side_effect=RuntimeError("clio unavailable")),
    ):
        assert len(asyncio.run(load_probe_config()).dependencies) == 6


def test_load_probe_config_uses_valid_override():
    item = {
        "service": "hestia",
        "interval_seconds": 30,
        "dependencies": [{"name": "db", "url": "http://x/health"}],
    }

    with patch("health_probe_runner.get_item", new=AsyncMock(return_value=item)):
        config = asyncio.run(load_probe_config())

    assert len(config.dependencies) == 1
    assert config.dependencies[0].name == "db"


def test_probe_runner_start_stop_lifecycle(monkeypatch):
    async def scenario():
        import health_probe_runner
        from config import settings

        monkeypatch.setattr(settings, "health_probe_enabled", True)
        monkeypatch.setattr(
            health_probe_runner, "run_probes", AsyncMock(return_value=[])
        )
        await start_probe_runner()
        task = health_probe_runner._runner_task
        assert task is not None
        await start_probe_runner()
        assert health_probe_runner._runner_task is task
        await stop_probe_runner()
        assert health_probe_runner._runner_task is None

    asyncio.run(scenario())


def test_probe_runner_disabled(monkeypatch):
    async def scenario():
        import health_probe_runner
        from config import settings

        monkeypatch.setattr(settings, "health_probe_enabled", False)
        await start_probe_runner()
        assert health_probe_runner._runner_task is None

    asyncio.run(scenario())


def test_probe_loop_survives_exception(monkeypatch):
    async def scenario():
        import health_probe_runner
        from config import settings

        monkeypatch.setattr(settings, "health_probe_enabled", True)
        monkeypatch.setattr(settings, "health_probe_interval_seconds", 0.01)
        monkeypatch.setattr(
            health_probe_runner,
            "run_probes",
            AsyncMock(side_effect=RuntimeError("boom")),
        )
        await start_probe_runner()
        await asyncio.sleep(0.05)
        assert (
            health_probe_runner._runner_task is not None
            and not health_probe_runner._runner_task.done()
        )
        await stop_probe_runner()

    asyncio.run(scenario())
