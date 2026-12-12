import asyncio
import os
from unittest.mock import AsyncMock, MagicMock, patch

import httpx

from self_health import (
    _collect_error_rate,
    _collect_latency_ms,
    check_dependencies,
    get_process_health,
    get_self_health,
)


def _mock_client():
    mock_client = MagicMock()
    mock_client.__aenter__.return_value = mock_client
    return mock_client


def test_get_process_health_fields():
    result = get_process_health()

    assert isinstance(result["uptime_seconds"], int)
    assert result["uptime_seconds"] >= 0
    assert isinstance(result["memory_rss_mb"], float)
    assert result["memory_rss_mb"] > 0
    assert isinstance(result["pid"], int)
    assert result["pid"] == os.getpid()


def test_check_dependencies_all_up():
    response = MagicMock(status_code=200, is_success=True)
    mock_client = _mock_client()
    mock_client.get = AsyncMock(return_value=response)

    with patch("self_health.httpx.AsyncClient", return_value=mock_client):
        dependencies = asyncio.run(check_dependencies())

    assert len(dependencies) == 6
    assert all(dependency["status"] == "up" for dependency in dependencies)


def test_check_dependencies_one_down_is_fail_soft():
    response = MagicMock(status_code=200, is_success=True)
    mock_client = _mock_client()

    async def get(url, **kwargs):
        if url.endswith("/ready") and "loki" in url:
            raise httpx.TimeoutException("timed out")
        return response

    mock_client.get = get

    with patch("self_health.httpx.AsyncClient", return_value=mock_client):
        dependencies = asyncio.run(check_dependencies())

    assert len(dependencies) == 6
    assert next(d for d in dependencies if d["name"] == "loki")["status"] == "down"
    assert all(
        dependency["status"] == "up"
        for dependency in dependencies
        if dependency["name"] != "loki"
    )


def test_get_self_health_aggregates_status():
    response = MagicMock(status_code=200, is_success=True)
    mock_client = _mock_client()
    mock_client.get = AsyncMock(return_value=response)

    with (
        patch("self_health.httpx.AsyncClient", return_value=mock_client),
        patch("self_health.get_deployment_images", return_value={"hestia": "abc1234"}),
        patch("self_health._collect_error_rate", new=AsyncMock(return_value=0.0)),
        patch("self_health._collect_latency_ms", new=AsyncMock(return_value=100.0)),
    ):
        result = asyncio.run(get_self_health())

    assert result["status"] == "healthy"
    assert result["version"] == "abc1234"
    assert result["service"] == "hestia"
    assert len(result["dependencies"]) == 6
    assert {metric["key"] for metric in result["metrics"]} == {
        "uptime",
        "error_rate",
        "latency",
    }
    assert isinstance(result["checked_at"], str)
    assert result["checked_at"]


def test_collect_error_rate_returns_zero_without_errors():
    async def query_result(promql):
        if "5.." in promql:
            return []
        return [{"metric": {}, "value": [1, "1.0"]}]

    with patch("self_health.query", new=AsyncMock(side_effect=query_result)):
        assert asyncio.run(_collect_error_rate()) == 0.0


def test_collect_error_rate_computes_ratio():
    async def query_result(promql):
        if "5.." in promql:
            return [{"metric": {}, "value": [1, "0.25"]}]
        return [{"metric": {}, "value": [1, "1.0"]}]

    with patch("self_health.query", new=AsyncMock(side_effect=query_result)):
        assert asyncio.run(_collect_error_rate()) == 0.25


def test_collect_error_rate_returns_none_on_query_error():
    with patch(
        "self_health.query",
        new=AsyncMock(side_effect=RuntimeError("query failed")),
    ):
        assert asyncio.run(_collect_error_rate()) is None


def test_collect_latency_ms_converts_seconds():
    with patch(
        "self_health.query",
        new=AsyncMock(return_value=[{"metric": {}, "value": [1, "0.5"]}]),
    ):
        assert asyncio.run(_collect_latency_ms()) == 500.0


def test_collect_latency_ms_returns_none_on_query_error():
    with patch(
        "self_health.query",
        new=AsyncMock(side_effect=RuntimeError("query failed")),
    ):
        assert asyncio.run(_collect_latency_ms()) is None


def test_self_health_endpoint_requires_admin(client, admin_headers, _cognito_configured):
    with patch(
        "src.main.get_self_health",
        new=AsyncMock(
            return_value={
                "service": "hestia",
                "status": "healthy",
                "dependencies": [],
            }
        ),
    ):
        unauthenticated = client.get("/api/v1/self-health")
        authenticated = client.get(
            "/api/v1/self-health",
            headers=admin_headers,
        )

    assert unauthenticated.status_code == 401
    assert authenticated.status_code == 200
