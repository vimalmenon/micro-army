import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import metrics_dashboard as md


def test_prometheus_constants_use_microservices_hestia_labels():
    for query in (md.RESPONSE_TIME_PROMQL, md.PORTFOLIO_VALUE_PROMQL):
        assert 'namespace="microservices"' in query
        assert 'service="hestia"' in query
    assert md.PYTHIA_LATENCY_PROMQL == md.RESPONSE_TIME_PROMQL
    assert "histogram_quantile(0.95" in md.RESPONSE_TIME_PROMQL
    assert "http_request_duration_seconds_bucket" in md.RESPONSE_TIME_PROMQL


def test_response_time_prometheus_failure_logs_with_exc_info_and_degrades(caplog):
    with (
        patch.object(md, "query_items", AsyncMock(return_value=[])),
        patch.object(md, "query", AsyncMock(side_effect=RuntimeError("prom down"))),
        patch.object(
            md,
            "get_portfolio",
            AsyncMock(return_value=SimpleNamespace(total_value=1000.0, currency="EUR")),
        ),
        caplog.at_level(logging.ERROR, logger="metrics_dashboard"),
    ):
        result = asyncio.run(md.build_analytics())

    assert result["response_time"] is None
    assert result["response_time_ms"] is None
    assert "response_time" in result["degraded"]
    assert result["portfolio_value"] == 1000.0
    assert any(
        record.name == "metrics_dashboard"
        and record.levelno == logging.ERROR
        and "analytics response-time query failed: prom down" in record.getMessage()
        and record.exc_info is not None
        for record in caplog.records
    )


def test_portfolio_prometheus_fallback_success_when_portfolio_has_no_value():
    query = AsyncMock(
        side_effect=[
            [{"metric": {}, "value": [100, "0.25"]}],
            [{"metric": {}, "value": [100, "1234.5"]}],
        ]
    )
    with (
        patch.object(md, "query_items", AsyncMock(return_value=[])),
        patch.object(md, "query", query),
        patch.object(md, "get_portfolio", AsyncMock(return_value=None)),
    ):
        result = asyncio.run(md.build_analytics())

    assert result["response_time_ms"] == 250.0
    assert result["portfolio_value"] == 1234.5
    assert result["degraded"] == []
    assert [call.args[0] for call in query.await_args_list] == [
        md.RESPONSE_TIME_PROMQL,
        md.PORTFOLIO_VALUE_PROMQL,
    ]


def test_portfolio_prometheus_fallback_failure_logs_exc_info_and_degrades(caplog):
    query = AsyncMock(
        side_effect=[
            [{"metric": {}, "value": [100, "0.25"]}],
            RuntimeError("portfolio prom down"),
        ]
    )
    with (
        patch.object(md, "query_items", AsyncMock(return_value=[])),
        patch.object(md, "query", query),
        patch.object(md, "get_portfolio", AsyncMock(return_value={})),
        caplog.at_level(logging.ERROR, logger="metrics_dashboard"),
    ):
        result = asyncio.run(md.build_analytics())

    assert result["response_time_ms"] == 250.0
    assert result["portfolio_value"] is None
    assert "portfolio" in result["degraded"]
    assert any(
        record.name == "metrics_dashboard"
        and record.levelno == logging.ERROR
        and "analytics portfolio value query failed: portfolio prom down"
        in record.getMessage()
        and record.exc_info is not None
        for record in caplog.records
    )
