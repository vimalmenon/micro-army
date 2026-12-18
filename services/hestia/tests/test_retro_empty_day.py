"""Empty-day behaviour tests for the daily retro module (COM-2245)."""

import asyncio
from unittest.mock import AsyncMock

import pytest
import retro

EMPTY_DAY = "2026-12-18"
EXPECTED_NO_DATA_LINE = "no data"


@pytest.fixture(autouse=True)
def isolate_hestia_api_key(monkeypatch):
    """Isolate HESTIA_API_KEY per test; never leak the real environment value."""
    monkeypatch.delenv("HESTIA_API_KEY", raising=False)
    yield


def test_build_retro_report_empty_day_emits_exact_no_data_line():
    report = retro.build_retro_report([], [], [], day=EMPTY_DAY)

    emitted_line = report["line"]
    # Confirm the exact string the retro module emits before asserting it.
    assert isinstance(emitted_line, str)
    assert emitted_line.strip() != ""
    assert emitted_line == EXPECTED_NO_DATA_LINE

    assert report["no_data"] is True
    assert report["day"] == EMPTY_DAY
    assert report["groomed"] == 0
    assert report["completed"] == 0


def test_run_retro_daily_with_empty_day_data_emits_no_data_line(monkeypatch):
    monkeypatch.setenv("HESTIA_API_KEY", "expected-key")
    fetch_issues = AsyncMock(return_value=[])
    fetch_history = AsyncMock(return_value=[])
    fetch_comments = AsyncMock(return_value=[])

    report = asyncio.run(
        retro.run_retro_daily(
            api_key="expected-key",
            day=EMPTY_DAY,
            fetch_issues=fetch_issues,
            fetch_history=fetch_history,
            fetch_comments=fetch_comments,
        )
    )

    fetch_issues.assert_awaited_once()
    fetch_history.assert_awaited_once()
    fetch_comments.assert_awaited_once()

    direct_line = retro.build_retro_report([], [], [], day=EMPTY_DAY)["line"]
    assert report["no_data"] is True
    assert report["day"] == EMPTY_DAY
    assert report["line"] == direct_line
    assert report["line"] == EXPECTED_NO_DATA_LINE
