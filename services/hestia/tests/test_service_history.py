"""Tests for historical service health."""

import asyncio
from unittest.mock import AsyncMock, patch

from service_history import get_service_history, parse_timeline


def test_parse_timeline_merges_and_sorts_series():
    series = [
        {"metric": {"pod": "atlas-a"}, "values": [[300, "1"], [600, "0"]]},
        {"metric": {"pod": "atlas-b"}, "values": [[300, "0"], [600, "0"], [900, "1"]]},
    ]
    assert parse_timeline(series) == [
        {"ts": 300, "up": 1},
        {"ts": 600, "up": 0},
        {"ts": 900, "up": 1},
    ]


def test_parse_timeline_ignores_malformed_values():
    series = [{"metric": {}, "values": [[100, "1"], [200, "not-a-number"], "garbage"]}]
    assert parse_timeline(series) == [{"ts": 100, "up": 1}]


def test_service_history_fails_soft():
    with patch(
        "service_history.query_range",
        new=AsyncMock(side_effect=RuntimeError("Prometheus unavailable")),
    ):
        result = asyncio.run(get_service_history("atlas"))

    assert result == {"name": "atlas", "timeline": [], "restarts": 0, "errors": 0}
