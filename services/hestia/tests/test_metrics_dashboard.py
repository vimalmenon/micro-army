import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import metrics_dashboard as md
from metrics_dashboard import get_service_metrics


def test_get_service_metrics_returns_all_metrics_and_values():
    fake_series = [
        {"metric": {"container": "hestia"}, "values": [[100, "1.5"], [160, "2.0"]]}
    ]

    with patch(
        "metrics_dashboard.query_range", new=AsyncMock(return_value=fake_series)
    ):
        result = asyncio.run(get_service_metrics("hestia", "1h", "1m"))

    assert result["name"] == "hestia"
    assert len(result["metrics"]) == 5
    expected = [{"ts": 100, "value": 1.5}, {"ts": 160, "value": 2.0}]
    assert all(metric["values"] == expected for metric in result["metrics"])
    assert (
        next(m for m in result["metrics"] if m["key"] == "restarts")["values"]
        == expected
    )


def test_get_service_metrics_maps_pythia_container_name():
    query = AsyncMock(return_value=[])

    with patch("metrics_dashboard.query_range", new=query):
        asyncio.run(get_service_metrics("pythia", "1h", "1m"))

    assert any(
        'container="pythia-api"' in call.args[0] for call in query.await_args_list
    )
    assert any('pod=~"pythia-api-.*"' in call.args[0] for call in query.await_args_list)


def test_get_service_metrics_fails_soft_per_metric():
    async def boom(promql, lookback="1h", step="1m"):
        raise RuntimeError("prometheus down")

    with patch("metrics_dashboard.query_range", new=AsyncMock(side_effect=boom)):
        result = asyncio.run(get_service_metrics("hestia", "1h", "1m"))

    assert len(result["metrics"]) == 5
    assert all(metric["values"] == [] for metric in result["metrics"])


import time

import metrics_dashboard as md


def test_series_state_fresh():
    now = int(time.time())
    fake_series = [{"values": [[now - 30, "1.0"], [now, "2.0"]]}]

    with patch(
        "metrics_dashboard.query_range", new=AsyncMock(return_value=fake_series)
    ):
        result = asyncio.run(get_service_metrics("hestia"))

    assert all(metric["state"] == md.TELEMETRY_FRESH for metric in result["metrics"])
    assert all(metric["point_count"] == 2 for metric in result["metrics"])
    assert all(metric["last_ts"] == now for metric in result["metrics"])
    assert result["telemetry"]["state"] == md.TELEMETRY_FRESH


def test_series_state_no_data():
    with patch("metrics_dashboard.query_range", new=AsyncMock(return_value=[])):
        result = asyncio.run(get_service_metrics("hestia"))

    assert all(metric["values"] == [] for metric in result["metrics"])
    assert all(metric["state"] == md.TELEMETRY_NO_DATA for metric in result["metrics"])
    assert all(metric["point_count"] == 0 for metric in result["metrics"])
    assert all(metric["last_ts"] is None for metric in result["metrics"])
    assert result["telemetry"]["state"] == md.TELEMETRY_NO_DATA
    assert all(
        state == md.TELEMETRY_NO_DATA
        for state in result["telemetry"]["series"].values()
    )


def test_series_state_stale():
    now = int(time.time())
    fake_series = [{"values": [[now - 1000, "1.0"]]}]

    with patch(
        "metrics_dashboard.query_range", new=AsyncMock(return_value=fake_series)
    ):
        result = asyncio.run(get_service_metrics("hestia"))

    assert all(metric["state"] == md.TELEMETRY_STALE for metric in result["metrics"])
    assert all(metric["last_ts"] == now - 1000 for metric in result["metrics"])
    assert result["telemetry"]["state"] == md.TELEMETRY_STALE


def test_service_state_precedence_mixed():
    now = int(time.time())
    fresh_series = [{"values": [[now - 10, "1.0"]]}]
    query = AsyncMock(
        side_effect=[fresh_series, [], fresh_series, fresh_series, fresh_series]
    )

    with patch("metrics_dashboard.query_range", new=query):
        result = asyncio.run(get_service_metrics("hestia"))

    states = set(result["telemetry"]["series"].values())
    assert md.TELEMETRY_FRESH in states
    assert md.TELEMETRY_NO_DATA in states
    assert result["telemetry"]["state"] == md.TELEMETRY_NO_DATA


def test_stale_threshold_from_step():
    with patch("metrics_dashboard.query_range", new=AsyncMock(return_value=[])):
        result_1m = asyncio.run(get_service_metrics("hestia", step="1m"))
        result_5m = asyncio.run(get_service_metrics("hestia", step="5m"))

    assert result_1m["telemetry"]["stale_after_s"] == 300
    assert result_5m["telemetry"]["stale_after_s"] == 1500


def test_classify_telemetry_unit():
    assert md.classify_telemetry([], 1000, 300) == (
        md.TELEMETRY_NO_DATA,
        None,
    )
    assert md.classify_telemetry([{"ts": 900, "value": 1}], 1000, 300) == (
        md.TELEMETRY_FRESH,
        900,
    )
    assert md.classify_telemetry([{"ts": 600, "value": 1}], 1000, 300) == (
        md.TELEMETRY_STALE,
        600,
    )
    assert md.classify_telemetry([{"ts": 700, "value": 1}], 1000, 300) == (
        md.TELEMETRY_FRESH,
        700,
    )


def test_build_analytics_happy_path_aggregates_leads_response_time_and_portfolio():
    leads = [
        {
            "seen_at": "2026-11-05T10:00:00Z",
            "history": [{"state": "contacted", "at": "2026-11-05T12:00:00Z"}],
        },
        {
            "seen_at": "2026-12-01T10:00:00Z",
            "history": [{"state": "contacted", "at": "2026-12-01T11:00:00Z"}],
        },
        {
            "seen_at": "2026-12-20T10:00:00Z",
            "history": [],
        },
    ]
    clio_query_items = AsyncMock(return_value=leads)
    prometheus_query = AsyncMock(
        return_value=[{"metric": {}, "value": [1700000000, "0.25"]}]
    )
    portfolio_fetch = AsyncMock(
        return_value=SimpleNamespace(total_value=1234.567, currency="EUR")
    )

    with (
        patch.object(md, "query_items", clio_query_items),
        patch.object(md, "query", prometheus_query),
        patch.object(md, "get_portfolio", portfolio_fetch),
    ):
        result = asyncio.run(md.build_analytics())

    assert result["leads_per_month"] == [
        {"month": "2026-11", "count": 1},
        {"month": "2026-12", "count": 2},
    ]
    assert result["response_time_ms"] == 250.0
    assert result["lead_response_time_hours"] == 1.5
    assert result["portfolio_value"] == 1234.57
    assert result["portfolio_currency"] == "EUR"
    assert result["degraded"] == []
    assert datetime.fromisoformat(result["generated_at"]).utcoffset() == timedelta(0)
    clio_query_items.assert_awaited_once_with(md.ANALYTICS_LEADS_APP)
    prometheus_query.assert_awaited_once_with(md.PYTHIA_LATENCY_PROMQL)
    portfolio_fetch.assert_awaited_once_with()


def test_build_analytics_clio_kv_failure_is_fail_soft_logs_error(caplog):
    with (
        patch.object(
            md, "query_items", AsyncMock(side_effect=RuntimeError("clio kv down"))
        ),
        patch.object(
            md,
            "query",
            AsyncMock(return_value=[{"metric": {}, "value": [1700000000, "0.25"]}]),
        ),
        patch.object(
            md,
            "get_portfolio",
            AsyncMock(return_value=SimpleNamespace(total_value=1234.5, currency="EUR")),
        ),
        caplog.at_level(logging.ERROR, logger="metrics_dashboard"),
    ):
        result = asyncio.run(md.build_analytics())

    assert result["leads_per_month"] == []
    assert result["lead_response_time_hours"] is None
    assert result["response_time_ms"] == 250.0
    assert result["portfolio_value"] == 1234.5
    assert result["degraded"] == ["leads"]
    assert any(
        rec.name == "metrics_dashboard"
        and rec.levelno == logging.ERROR
        and "analytics leads query failed: clio kv down" in rec.getMessage()
        and rec.exc_info is not None
        for rec in caplog.records
    )


def test_build_analytics_prometheus_failure_is_fail_soft_logs_error(caplog):
    with (
        patch.object(md, "query_items", AsyncMock(return_value=[])),
        patch.object(
            md, "query", AsyncMock(side_effect=RuntimeError("prometheus down"))
        ),
        patch.object(
            md,
            "get_portfolio",
            AsyncMock(return_value=SimpleNamespace(total_value=50.0, currency="EUR")),
        ),
        caplog.at_level(logging.ERROR, logger="metrics_dashboard"),
    ):
        result = asyncio.run(md.build_analytics())

    assert result["leads_per_month"] == []
    assert result["response_time_ms"] is None
    assert result["lead_response_time_hours"] is None
    assert result["portfolio_value"] == 50.0
    assert result["degraded"] == ["response_time"]
    assert any(
        rec.name == "metrics_dashboard"
        and rec.levelno == logging.ERROR
        and "analytics response-time query failed: prometheus down" in rec.getMessage()
        and rec.exc_info is not None
        for rec in caplog.records
    )


def test_build_analytics_portfolio_failure_is_fail_soft_logs_error_with_traceback(caplog):
    with (
        patch.object(md, "query_items", AsyncMock(return_value=[])),
        patch.object(md, "query", AsyncMock(return_value=[])),
        patch.object(
            md, "get_portfolio", AsyncMock(side_effect=RuntimeError("yfinance down"))
        ),
        caplog.at_level(logging.ERROR, logger="metrics_dashboard"),
    ):
        result = asyncio.run(md.build_analytics())

    assert result["leads_per_month"] == []
    assert result["response_time_ms"] is None
    assert result["portfolio_value"] is None
    assert result["portfolio_currency"] == "EUR"
    assert result["degraded"] == ["portfolio"]
    assert any(
        rec.name == "metrics_dashboard"
        and rec.levelno == logging.ERROR
        and "analytics portfolio fetch failed: yfinance down" in rec.getMessage()
        and rec.exc_info is not None
        for rec in caplog.records
    )
