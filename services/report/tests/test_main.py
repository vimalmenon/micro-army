import asyncio
import logging
from unittest.mock import AsyncMock, patch

import main
from models import DailyReport, Report

DURATION_FIELDS = (
    "median_grooming_duration",
    "mean_grooming_duration",
    "median_cycle_duration",
    "mean_cycle_duration",
)


def test_generate_report_emits_logger_info_on_success(caplog):
    stats = {
        "median_grooming_duration": 1.0,
        "mean_grooming_duration": 2.0,
        "median_cycle_duration": 3.0,
        "mean_cycle_duration": 4.0,
    }
    with (
        patch.object(main, "compute_duration_stats", AsyncMock(return_value=stats)),
        caplog.at_level(logging.INFO, logger="main"),
    ):
        report = asyncio.run(main.generate_report([]))

    assert isinstance(report, Report)
    assert report.median_grooming_duration == 1.0
    info = [
        r
        for r in caplog.records
        if r.levelno == logging.INFO and "Generated report" in r.getMessage()
    ]
    assert len(info) == 1


def test_generate_report_logs_logger_error_and_returns_fail_soft_response(caplog):
    helper = AsyncMock(side_effect=ValueError("malformed timestamp 2026-99-99"))
    with (
        patch.object(main, "compute_duration_stats", helper),
        caplog.at_level(logging.ERROR, logger="main"),
    ):
        report = asyncio.run(main.generate_report([{"started_at": "bad"}]))

    assert isinstance(report, Report)
    assert all(getattr(report, field) is None for field in DURATION_FIELDS)
    errors = [
        r
        for r in caplog.records
        if r.levelno == logging.ERROR
        and "Failed to compute report duration statistics" in r.getMessage()
    ]
    assert len(errors) == 1
    assert "malformed timestamp" in errors[0].getMessage()


STATS = {
    "median_grooming_duration": 3600.0,
    "mean_grooming_duration": 5400.0,
    "median_cycle_duration": 7200.0,
    "mean_cycle_duration": 9000.0,
}


def test_generate_report_awaits_duration_statistics_helper_and_populates_fields():
    records = [
        {
            "grooming_started_at": "2026-12-18T00:00:00Z",
            "grooming_completed_at": "2026-12-18T01:00:00Z",
        }
    ]
    helper = AsyncMock(return_value=STATS)
    with patch.object(main, "compute_duration_stats", helper):
        result = asyncio.run(main.generate_report(records))

    helper.assert_awaited_once_with(records)
    assert isinstance(result, Report)
    assert result.median_grooming_duration == 3600.0
    assert result.mean_grooming_duration == 5400.0
    assert result.median_cycle_duration == 7200.0
    assert result.mean_cycle_duration == 9000.0


def test_generate_report_awaits_helper_when_mocked_with_direct_awaitable():
    helper = AsyncMock(return_value=STATS)
    with patch.object(main, "compute_duration_stats", helper):
        coro = main.generate_report([])
        result = asyncio.run(coro)

    assert helper.await_count == 1
    assert result.model_dump(include=set(STATS)) == STATS


def test_report_and_dailyreport_model_defaults() -> None:
    for report in (Report(), DailyReport()):
        assert report.day is None
        assert report.groomed == 0
        assert report.completed == 0
        assert report.no_data is False
        assert report.line == ""
        assert report.metrics == {}
        assert report.bullets == []
        assert report.qa_pass == 0
        assert report.qa_fail == 0
        assert report.qa_results == []
        assert report.median_grooming_duration is None
        assert report.mean_grooming_duration is None
        assert report.median_cycle_duration is None
        assert report.mean_cycle_duration is None


def test_get_report_returns_report():
    report = asyncio.run(main.get_report())

    assert isinstance(report, Report)
