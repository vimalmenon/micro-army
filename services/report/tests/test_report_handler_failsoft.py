import asyncio
import logging
from unittest.mock import AsyncMock, patch

import main
from models import Report


def _malformed_records():
    return [
        {
            "grooming_started_at": "not-a-date",
            "grooming_completed_at": "still-not-a-date",
            "started_at": "2026-99-99",
            "completed_at": "bad",
        },
        {
            "grooming_started_at": 123,
            "grooming_completed_at": None,
            "started_at": "2026-12-18T00:00:00Z",
            "completed_at": "invalid",
        },
    ]


def _valid_records():
    return [
        {
            "grooming_started_at": "2026-12-18T00:00:00Z",
            "grooming_completed_at": "2026-12-18T01:00:00Z",
            "started_at": "2026-12-18T00:00:00Z",
            "completed_at": "2026-12-18T02:00:00Z",
        },
        {
            "grooming_started_at": "2026-12-18T00:00:00Z",
            "grooming_completed_at": "2026-12-18T03:00:00Z",
            "started_at": "2026-12-18T00:00:00Z",
            "completed_at": "2026-12-18T06:00:00Z",
        },
    ]


def test_build_report_returns_report_with_none_durations_on_malformed_timestamps():
    report = asyncio.run(
        main.build_report(records=_malformed_records(), day="2026-12-18")
    )

    assert isinstance(report, Report)
    assert report.day == "2026-12-18"
    assert report.median_grooming_duration is None
    assert report.mean_grooming_duration is None
    assert report.median_cycle_duration is None
    assert report.mean_cycle_duration is None


def test_handler_catches_duration_helper_exception_and_returns_response(caplog):
    failing = AsyncMock(side_effect=ValueError("bad timestamp 2026-13-99"))

    with (
        patch.object(main, "compute_duration_stats", failing),
        caplog.at_level(logging.ERROR, logger="main"),
    ):
        report = asyncio.run(
            main.report_handler(records=_malformed_records(), day="2026-12-18")
        )

    assert isinstance(report, Report)
    assert report.median_grooming_duration is None
    assert report.mean_grooming_duration is None
    assert report.median_cycle_duration is None
    assert report.mean_cycle_duration is None
    failing.assert_awaited_once_with(records=_malformed_records())
    assert any(
        record.levelname == "ERROR"
        and "report duration computation failed for day 2026-12-18"
        in record.getMessage()
        and "bad timestamp 2026-13-99" in record.getMessage()
        for record in caplog.records
    )


def test_handler_populates_durations_and_logs_info_on_success(caplog):
    with caplog.at_level(logging.INFO, logger="main"):
        report = asyncio.run(
            main.report_handler(records=_valid_records(), day="2026-12-18")
        )

    assert isinstance(report, Report)
    assert report.median_grooming_duration == 2 * 3600
    assert report.mean_grooming_duration == 2 * 3600
    assert report.median_cycle_duration == 4 * 3600
    assert report.mean_cycle_duration == 4 * 3600
    assert any(
        record.levelname == "INFO"
        and "Generated daily report for 2026-12-18" in record.getMessage()
        for record in caplog.records
    )


def test_report_handler_aliases_and_awaitable_helper_supported(caplog):
    helper = AsyncMock(
        return_value={
            "median_grooming_duration": 3600.0,
            "mean_grooming_duration": 3600.0,
            "median_cycle_duration": 7200.0,
            "mean_cycle_duration": 7200.0,
        }
    )
    assert main.get_report is main.report_handler

    with (
        patch.object(main, "compute_duration_stats", helper),
        caplog.at_level(logging.INFO, logger="main"),
    ):
        report = asyncio.run(main.get_report(day="2026-12-18"))

    assert isinstance(report, Report)
    assert report.median_grooming_duration == 3600.0
    assert report.mean_grooming_duration == 3600.0
    assert report.median_cycle_duration == 7200.0
    assert report.mean_cycle_duration == 7200.0
    helper.assert_awaited_once_with(records=[])
    assert any(
        record.levelname == "INFO"
        and "Generated daily report for 2026-12-18" in record.getMessage()
        for record in caplog.records
    )
