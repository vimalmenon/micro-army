"""Tests for anomaly_explainer.py (cause + deep-links)."""

import asyncio
from unittest.mock import AsyncMock, patch

from anomaly_explainer import explain, grafana_explore_url, loki_explore_url


def test_grafana_url_contains_datasource():
    url = grafana_explore_url("up")
    assert "explore" in url
    assert "datasource" in url


def test_loki_url_contains_datasource():
    url = loki_explore_url('{app="sophia"}')
    assert "Loki" in url


class TestExplain:
    def test_returns_generated_text(self):
        with patch("anomaly_explainer.generate_text", new=AsyncMock(return_value="It's a CPU spike.")):
            result = asyncio.run(explain("sophia", "cpu", "90", "mean 10", ["log line"]))
        assert result == "It's a CPU spike."
