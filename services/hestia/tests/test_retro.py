"""Scaffold tests for the daily retro module (COM-2242)."""

import asyncio
from unittest.mock import AsyncMock

import pytest

import retro


@pytest.fixture(autouse=True)
def isolate_hestia_api_key(monkeypatch):
    """Isolate HESTIA_API_KEY per test; never leak the real environment value."""
    monkeypatch.delenv("HESTIA_API_KEY", raising=False)
    yield


def test_retro_module_exposes_entry_point():
    assert callable(retro.build_retro_report)
    assert callable(retro.run_retro_daily)
    assert issubclass(retro.RetroAuthError, PermissionError)


@pytest.mark.parametrize(
    ("expected_key", "api_key"),
    [
        pytest.param(None, None, id="both-missing"),
        pytest.param("expected-key", None, id="provided-key-missing"),
        pytest.param(None, "expected-key", id="environment-key-missing"),
    ],
)
def test_run_retro_daily_raises_when_api_key_missing(monkeypatch, expected_key, api_key):
    if expected_key is not None:
        monkeypatch.setenv("HESTIA_API_KEY", expected_key)
    fetch_issues = AsyncMock()
    fetch_history = AsyncMock()
    fetch_comments = AsyncMock()

    with pytest.raises(retro.RetroAuthError, match="HESTIA_API_KEY"):
        asyncio.run(
            retro.run_retro_daily(
                api_key=api_key,
                fetch_issues=fetch_issues,
                fetch_history=fetch_history,
                fetch_comments=fetch_comments,
            )
        )

    fetch_issues.assert_not_awaited()
    fetch_history.assert_not_awaited()
    fetch_comments.assert_not_awaited()


@pytest.mark.parametrize("api_key", ["wrong-key", "wrong-\u00e9"])
def test_run_retro_daily_raises_when_api_key_invalid(monkeypatch, api_key):
    monkeypatch.setenv("HESTIA_API_KEY", "expected-key")
    fetch_issues = AsyncMock()

    with pytest.raises(retro.RetroAuthError, match="HESTIA_API_KEY"):
        asyncio.run(retro.run_retro_daily(api_key=api_key, fetch_issues=fetch_issues))

    fetch_issues.assert_not_awaited()


def test_run_retro_daily_with_valid_api_key_awaits_fetchers_and_returns_no_data(monkeypatch):
    monkeypatch.setenv("HESTIA_API_KEY", "expected-key")
    fetch_issues = AsyncMock(return_value=[])
    fetch_history = AsyncMock(return_value=[])
    fetch_comments = AsyncMock(return_value=[])

    result = asyncio.run(
        retro.run_retro_daily(
            api_key="expected-key",
            day="2026-12-18",
            fetch_issues=fetch_issues,
            fetch_history=fetch_history,
            fetch_comments=fetch_comments,
        )
    )

    fetch_issues.assert_awaited_once()
    fetch_history.assert_awaited_once()
    fetch_comments.assert_awaited_once()
    assert result["day"] == "2026-12-18"
    assert result["line"] == "no data"
