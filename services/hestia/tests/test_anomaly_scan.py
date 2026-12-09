"""Tests for anomaly_scan.py (orchestration)."""

import asyncio
from unittest.mock import AsyncMock, patch

from athena_client import UpstreamError
from anomaly_scan import run_scan

CHECK = {"name": "cpu_saturation", "severity": "warning", "promql": "rate(...)"}


def _history(values):
    return [
        {
            "metric": {"pod": "sophia-abc-123", "container": "sophia"},
            "values": [[t, str(v)] for t, v in enumerate(values)],
        }
    ]


def _current(value):
    return [{"metric": {"pod": "sophia-abc-123", "container": "sophia"}, "value": [0, str(value)]}]


class TestRunScan:
    def test_flags_anomalous_series(self):
        with (
            patch("anomaly_scan.CHECK_DEFS", [CHECK]),
            patch("anomaly_scan.query_range", new=AsyncMock(return_value=_history([1.0, 1.1, 0.9, 1.0]))),
            patch("anomaly_scan.query", new=AsyncMock(return_value=_current(50.0))),
            patch("anomaly_scan.explain", new=AsyncMock(return_value="spike cause")),
            patch("anomaly_scan.query_logs", new=AsyncMock(return_value=["log"])),
        ):
            result = asyncio.run(run_scan())
        assert len(result) == 1
        assert result[0].service == "sophia"
        assert result[0].metric == "cpu_saturation"
        assert result[0].cause == "spike cause"

    def test_no_anomaly_when_flat(self):
        with (
            patch("anomaly_scan.CHECK_DEFS", [CHECK]),
            patch("anomaly_scan.query_range", new=AsyncMock(return_value=_history([1.0, 1.1, 0.9, 1.0]))),
            patch("anomaly_scan.query", new=AsyncMock(return_value=_current(1.05))),
            patch("anomaly_scan.explain", new=AsyncMock(return_value="")),
            patch("anomaly_scan.query_logs", new=AsyncMock(return_value=[])),
        ):
            result = asyncio.run(run_scan())
        assert result == []

    def test_fail_soft_when_upstream_down(self):
        with (
            patch("anomaly_scan.CHECK_DEFS", [CHECK]),
            patch("anomaly_scan.query_range", new=AsyncMock(side_effect=UpstreamError("boom"))),
        ):
            result = asyncio.run(run_scan())
        assert result == []

    def test_fail_soft_when_loki_down(self):
        with (
            patch("anomaly_scan.CHECK_DEFS", [CHECK]),
            patch("anomaly_scan.query_range", new=AsyncMock(return_value=_history([1.0, 1.1, 0.9, 1.0]))),
            patch("anomaly_scan.query", new=AsyncMock(return_value=_current(50.0))),
            patch("anomaly_scan.query_logs", new=AsyncMock(side_effect=Exception("connection refused"))),
            patch("anomaly_scan.explain", new=AsyncMock(return_value="spike cause")),
        ):
            result = asyncio.run(run_scan())
        assert len(result) == 1
        assert result[0].cause == "spike cause"

    def test_fail_soft_when_llm_down(self):
        with (
            patch("anomaly_scan.CHECK_DEFS", [CHECK]),
            patch("anomaly_scan.query_range", new=AsyncMock(return_value=_history([1.0, 1.1, 0.9, 1.0]))),
            patch("anomaly_scan.query", new=AsyncMock(return_value=_current(50.0))),
            patch("anomaly_scan.query_logs", new=AsyncMock(return_value=[])),
            patch("anomaly_scan.explain", new=AsyncMock(side_effect=Exception("llm down"))),
        ):
            result = asyncio.run(run_scan())
        assert len(result) == 1
        assert "unavailable" in result[0].cause
