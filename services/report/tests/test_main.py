import asyncio
import logging
from unittest.mock import AsyncMock, patch

import main
from models import Report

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
