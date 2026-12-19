import asyncio
import logging
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

import main
from models import Report

FAKE_STATS = {
    "median_grooming_duration": 3600.0,
    "mean_grooming_duration": 5400.0,
    "median_cycle_duration": 7200.0,
    "mean_cycle_duration": 9000.0,
}


def test_report_model_has_four_duration_fields_with_none_defaults():
    report = Report()
    for field in FAKE_STATS:
        assert field in Report.model_fields
        assert getattr(report, field) is None


def test_handler_delegates_to_duration_statistics_helper_and_populates_fields():
    records = [{"grooming_started_at": "x"}]
    stats_helper = AsyncMock(return_value=FAKE_STATS)
    with patch.object(main, "compute_duration_stats", stats_helper):
        result = asyncio.run(main.generate_report(records))

    stats_helper.assert_awaited_once_with(records)
    assert isinstance(result, Report)
    assert result.model_dump(include=set(FAKE_STATS)) == FAKE_STATS


def test_generate_report_logs_info_on_success(caplog):
    with (
        patch.object(main, "compute_duration_stats", AsyncMock(return_value={})),
        caplog.at_level(logging.INFO, logger="main"),
    ):
        result = asyncio.run(main.generate_report([]))

    assert all(getattr(result, field) is None for field in FAKE_STATS)
    assert any(
        record.levelno == logging.INFO and "Generated report" in record.getMessage()
        for record in caplog.records
    )


def test_generate_report_malformed_timestamp_helper_exception_logs_error_and_fails_soft(caplog):
    helper = AsyncMock(side_effect=ValueError("bad timestamp"))
    with (
        patch.object(main, "compute_duration_stats", helper),
        caplog.at_level(logging.ERROR, logger="main"),
    ):
        result = asyncio.run(main.generate_report([{"grooming_started_at": "not-a-date"}]))

    assert all(getattr(result, field) is None for field in FAKE_STATS)
    assert any(
        record.levelno == logging.ERROR
        and "Failed to compute report duration statistics" in record.getMessage()
        and "bad timestamp" in record.getMessage()
        for record in caplog.records
    )


def test_generate_report_accepts_null_stats_from_sync_helper_for_malformed_timestamps():
    result = asyncio.run(main.generate_report([{"grooming_started_at": "not-a-date"}]))

    assert all(getattr(result, field) is None for field in FAKE_STATS)


def test_route_returns_report_with_duration_fields():
    with (
        patch.object(main, "compute_duration_stats", AsyncMock(return_value=FAKE_STATS)),
        TestClient(main.app) as client,
    ):
        response = client.get("/report")

    assert response.status_code == 200
    payload = response.json()
    assert {field: payload[field] for field in FAKE_STATS} == FAKE_STATS
