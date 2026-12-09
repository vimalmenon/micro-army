import asyncio
from unittest.mock import AsyncMock, patch

from metrics_dashboard import get_service_metrics


def test_get_service_metrics_returns_all_metrics_and_values():
    fake_series = [{"metric": {"container": "hestia"}, "values": [[100, "1.5"], [160, "2.0"]]}]

    with patch("metrics_dashboard.query_range", new=AsyncMock(return_value=fake_series)):
        result = asyncio.run(get_service_metrics("hestia", "1h", "1m"))

    assert result["name"] == "hestia"
    assert len(result["metrics"]) == 5
    expected = [{"ts": 100, "value": 1.5}, {"ts": 160, "value": 2.0}]
    assert all(metric["values"] == expected for metric in result["metrics"])
    assert next(m for m in result["metrics"] if m["key"] == "restarts")["values"] == expected


def test_get_service_metrics_maps_pythia_container_name():
    query = AsyncMock(return_value=[])

    with patch("metrics_dashboard.query_range", new=query):
        asyncio.run(get_service_metrics("pythia", "1h", "1m"))

    assert any('container="pythia-api"' in call.args[0] for call in query.await_args_list)
    assert any('pod=~"pythia-api-.*"' in call.args[0] for call in query.await_args_list)


def test_get_service_metrics_fails_soft_per_metric():
    async def boom(promql, lookback="1h", step="1m"):
        raise RuntimeError("prometheus down")

    with patch("metrics_dashboard.query_range", new=AsyncMock(side_effect=boom)):
        result = asyncio.run(get_service_metrics("hestia", "1h", "1m"))

    assert len(result["metrics"]) == 5
    assert all(metric["values"] == [] for metric in result["metrics"])
