"""Scaffold tests for the daily retro module (COM-2242)."""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest
import retro
from config import settings
from fastapi import HTTPException
from fastapi.testclient import TestClient
from src import main

RETRO_DAILY_PATH = "/internal/retro/daily"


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


@pytest.fixture
def retro_api_key(monkeypatch):
    key = "internal-secret"
    monkeypatch.setattr(settings, "api_key", key)
    monkeypatch.setenv("HESTIA_API_KEY", key)
    return key


@pytest.mark.parametrize("created_id", ["retro-2026-12-18", "stored-retro-2026-12-18"])
def test_persist_retro_story_puts_payload_by_app_and_id_and_logs_creation(created_id):
    payload = {
        "title": "Retro \u2014 2026-12-18",
        "labels": ["retro:daily"],
        "description": "metrics",
        "created_at": "2026-12-18T00:00:00+00:00",
        "updated_at": "2026-12-18T00:00:00+00:00",
    }
    created = {"id": created_id, **payload}
    with (
        patch.object(main.clio_client, "put_item", new=AsyncMock(return_value=created)) as put,
        patch.object(main.logger, "info") as info,
    ):
        identifier = asyncio.run(main.persist_retro_story("retro", "retro-2026-12-18", payload))

    assert identifier == created_id
    put.assert_awaited_once_with("retro", "retro-2026-12-18", **payload)
    info.assert_called_once_with("created daily retro story %s in app %s", created_id, "retro")


def test_persist_retro_story_falls_back_to_requested_id_when_response_missing_id():
    payload = {"title": "x"}
    requested_id = "retro-2026-12-18"
    with (
        patch.object(main.clio_client, "put_item", new=AsyncMock(return_value={})) as put,
        patch.object(main.logger, "info") as info,
    ):
        identifier = asyncio.run(main.persist_retro_story("retro", requested_id, payload))

    assert identifier == requested_id
    put.assert_awaited_once_with("retro", requested_id, **payload)
    info.assert_called_once_with("created daily retro story %s in app %s", requested_id, "retro")


def test_persist_retro_story_propagates_put_item_errors():
    with (
        patch.object(main.clio_client, "put_item", new=AsyncMock(side_effect=RuntimeError("clio down"))),
        patch.object(main.logger, "info") as info,
    ):
        with pytest.raises(RuntimeError, match="clio down"):
            asyncio.run(main.persist_retro_story("retro", "retro-2026-12-18", {"title": "x"}))

    info.assert_not_called()


def test_retro_daily_route_registered_post_only(app):
    (route,) = [route for route in app.routes if route.path == RETRO_DAILY_PATH]
    assert route.methods == {"POST"}
    assert route.tags == ["internal"]
    assert not any(route.path == "/api/v1/internal/retro/daily" for route in app.routes)


def test_retro_daily_requires_api_key_returns_401_missing_and_invalid(
    client: TestClient, retro_api_key
):
    with patch("src.main.retro.run_retro_daily", new=AsyncMock()) as run:
        assert client.post(RETRO_DAILY_PATH).status_code == 401
        assert client.post(RETRO_DAILY_PATH, headers={"X-API-Key": "wrong"}).status_code == 401
        assert client.post(RETRO_DAILY_PATH, headers={"HESTIA_API_KEY": "wrong"}).status_code == 401
    run.assert_not_awaited()


def test_require_retro_daily_auth_raises_http_exception_with_pytest_raises(retro_api_key):
    from src.main import require_retro_daily_auth

    with pytest.raises(HTTPException) as missing:
        asyncio.run(require_retro_daily_auth(x_api_key=None, hestia_api_key=None))
    assert missing.value.status_code == 401

    with pytest.raises(HTTPException) as invalid:
        asyncio.run(require_retro_daily_auth(x_api_key="wrong", hestia_api_key=None))
    assert invalid.value.status_code == 401

    assert asyncio.run(
        require_retro_daily_auth(x_api_key=retro_api_key, hestia_api_key=None)
    ) is None


@pytest.mark.parametrize("header", ["X-API-Key", "HESTIA_API_KEY"])
def test_retro_daily_valid_key_awaits_runner_and_returns_result(
    client: TestClient, retro_api_key, header
):
    result = {"day": "2026-12-18", "line": "no data"}
    with patch("src.main.retro.run_retro_daily", new=AsyncMock(return_value=result)) as run:
        response = client.post(RETRO_DAILY_PATH, headers={header: retro_api_key})
    assert response.status_code == 200
    assert response.json() == result
    run.assert_awaited_once_with(api_key=retro_api_key)


def test_retro_daily_runner_failure_returns_502(client: TestClient, retro_api_key):
    with patch("src.main.retro.run_retro_daily", new=AsyncMock(side_effect=RuntimeError("boom"))):
        response = client.post(RETRO_DAILY_PATH, headers={"X-API-Key": retro_api_key})
    assert response.status_code == 502
    assert response.json() == {"detail": "boom"}
