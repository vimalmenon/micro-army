import asyncio
import logging

from main import build_report_response, generate_report, report_handler
from models import ReportResponse


def test_malformed_timestamp_logs_one_error_with_context_and_no_secrets(caplog):
    records = [
        {
            "grooming_started_at": "not-a-timestamp",
            "grooming_completed_at": "2026-12-18T02:00:00Z",
            "secret": "super-secret-token",
        }
    ]
    with caplog.at_level(logging.ERROR, logger="main"):
        result = asyncio.run(build_report_response(records))

    assert isinstance(result, ReportResponse)
    assert result.model_dump() == {
        "median_grooming_duration": None,
        "mean_grooming_duration": None,
        "median_cycle_duration": None,
        "mean_cycle_duration": None,
    }
    errors = [r for r in caplog.records if r.levelname == "ERROR"]
    assert len(errors) == 1
    message = errors[0].getMessage()
    assert "not-a-timestamp" in message
    assert "grooming_started_at" in message
    assert "super-secret-token" not in message
    assert report_handler is build_report_response
    assert generate_report is build_report_response


def test_valid_timestamps_return_optional_duration_values():
    records = [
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
            "completed_at": "2026-12-18T04:00:00Z",
        },
    ]
    result = asyncio.run(build_report_response(records))
    assert result.median_grooming_duration == 2 * 3600
    assert result.mean_grooming_duration == 2 * 3600
    assert result.median_cycle_duration == 3 * 3600
    assert result.mean_cycle_duration == 3 * 3600
