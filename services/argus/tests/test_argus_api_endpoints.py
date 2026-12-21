import asyncio
from unittest.mock import AsyncMock, MagicMock

import httpx
import main
import pytest
import store
from fastapi.testclient import TestClient


@pytest.fixture
def client():
    main._attempts.clear()
    with TestClient(main.app) as client:
        yield client
    main._attempts.clear()


@pytest.fixture
def record():
    return {
        "id": "abc123",
        "name": "Dashboard",
        "scene": "Dashboard",
        "website": "admin",
        "viewport": "desktop",
        "scope": "screen",
        "s3_key": "images/screenshots/abc123.png",
        "url": "http://atlas/bytes?name=abc123.png",
        "source_url": "https://example.com/dashboard",
        "created_at": "2026-01-02T00:00:00Z",
        "capture_status": "done",
        "capture_error": None,
        "capture_job": "capture-abc123",
    }


@pytest.fixture
def context(record):
    return {
        "screenshot_id": "abc123",
        **{
            key: record[key]
            for key in (
                "scene",
                "website",
                "viewport",
                "scope",
                "url",
                "source_url",
                "capture_status",
                "capture_error",
                "capture_job",
            )
        },
    }


@pytest.fixture
def screenshot_mocks(monkeypatch, record):
    monkeypatch.setattr(main, "get_screenshot", AsyncMock(return_value=record))
    monkeypatch.setattr(
        main, "sync_capture_status", AsyncMock(side_effect=lambda item: item)
    )
    monkeypatch.setattr(
        main, "get_screenshot_suggestions", AsyncMock(return_value=None)
    )


def test_capture_status_returns_screen_context(
    client, record, context, screenshot_mocks
):
    response = client.get("/screenshots/abc123/capture-status")

    assert response.status_code == 200
    assert response.json() == context
    main.get_screenshot.assert_awaited_once_with("abc123")
    main.sync_capture_status.assert_awaited_once_with(record)


@pytest.mark.parametrize("state", ["pending", "running", "failed"])
def test_capture_status_exposes_state_and_error(
    client, record, screenshot_mocks, state
):
    error = "BackoffLimitExceeded: bad url" if state == "failed" else None
    record.update(capture_status=state, capture_error=error)

    response = client.get("/screenshots/abc123/capture-status")

    assert response.status_code == 200
    assert response.json()["capture_status"] == state
    assert response.json()["capture_error"] == error


@pytest.mark.parametrize("endpoint", ["capture-status", "suggestions"])
def test_unknown_screenshot_returns_404(client, screenshot_mocks, endpoint):
    main.get_screenshot.return_value = None

    response = client.get(f"/screenshots/unknown/{endpoint}")

    assert response.status_code == 404
    assert response.json() == {"detail": "screenshot not found"}
    main.sync_capture_status.assert_not_awaited()
    main.get_screenshot_suggestions.assert_not_awaited()


def test_capture_status_returns_synced_state(client, record, screenshot_mocks):
    record["capture_status"] = "pending"
    main.sync_capture_status.side_effect = None
    main.sync_capture_status.return_value = {
        **record,
        "capture_status": "failed",
        "capture_error": "capture job not found",
    }

    response = client.get("/screenshots/abc123/capture-status")

    assert response.status_code == 200
    assert response.json()["capture_status"] == "failed"
    assert response.json()["capture_error"] == "capture job not found"
    main.sync_capture_status.assert_awaited_once_with(record)


def test_suggestions_returns_persisted_fields_and_context(
    client, context, screenshot_mocks
):
    suggestion = {
        "title": "T",
        "description": "D",
        "severity": "high",
        "component": "Card",
        "standard": "Hierarchy",
    }
    main.get_screenshot_suggestions.return_value = {
        "id": "abc123",
        "screenshot_id": "abc123",
        "status": "done",
        "suggestions": [suggestion, {"title": "", "description": "", "severity": "x"}],
        "error": None,
        "warnings": ["w"],
        "standards_article": "design-standards",
        "generated_at": "2026-01-03T00:00:00Z",
    }

    response = client.get("/screenshots/abc123/suggestions")

    assert response.status_code == 200
    assert response.json() == {
        **context,
        "status": "done",
        "suggestions": [suggestion],
        "error": None,
        "warnings": ["w"],
        "standards_article": "design-standards",
        "generated_at": "2026-01-03T00:00:00Z",
    }
    main.get_screenshot_suggestions.assert_awaited_once_with("abc123")


@pytest.mark.parametrize("severity", ["urgent", ["high"]])
def test_suggestions_normalizes_invalid_entries(client, screenshot_mocks, severity):
    main.get_screenshot_suggestions.return_value = {
        "suggestions": [None, "ignored", {}, {"description": "D", "severity": severity}]
    }

    response = client.get("/screenshots/abc123/suggestions")

    assert response.status_code == 200
    assert response.json()["status"] == "done"
    assert response.json()["suggestions"] == [
        {
            "title": "",
            "description": "D",
            "severity": "medium",
            "component": "",
            "standard": "",
        }
    ]


def test_suggestions_returns_stored_failure(client, context, screenshot_mocks):
    main.get_screenshot_suggestions.return_value = {
        "status": "failed",
        "error": "vision analysis failed: offline",
        "warnings": ["offline"],
    }

    response = client.get("/screenshots/abc123/suggestions")

    assert response.status_code == 200
    assert response.json() == {
        **context,
        "status": "failed",
        "suggestions": [],
        "error": "vision analysis failed: offline",
        "warnings": ["offline"],
        "standards_article": "design-standards",
        "generated_at": None,
    }


@pytest.mark.parametrize(
    ("state", "status"),
    [("pending", "pending"), ("running", "pending"), ("done", "none"), (None, "none")],
)
def test_missing_suggestions_uses_capture_state(
    client, record, context, screenshot_mocks, state, status
):
    record["capture_status"] = state

    response = client.get("/screenshots/abc123/suggestions")

    assert response.status_code == 200
    assert response.json() == {
        **context,
        "capture_status": state,
        "status": status,
        "suggestions": [],
        "error": None,
        "warnings": [],
        "standards_article": "design-standards",
        "generated_at": None,
    }


def test_missing_suggestions_uses_synced_capture_state(
    client, record, screenshot_mocks
):
    record["capture_status"] = "pending"
    main.sync_capture_status.side_effect = None
    main.sync_capture_status.return_value = {**record, "capture_status": "done"}

    response = client.get("/screenshots/abc123/suggestions")

    assert response.status_code == 200
    assert response.json()["capture_status"] == "done"
    assert response.json()["status"] == "none"
    assert response.json()["suggestions"] == []
    main.sync_capture_status.assert_awaited_once_with(record)


def test_suggestions_survives_capture_lookup_failure(client, record, monkeypatch):
    record["capture_status"] = "running"
    monkeypatch.setattr(main, "get_screenshot", AsyncMock(return_value=record))
    monkeypatch.setattr(
        main, "get_capture_job", AsyncMock(side_effect=RuntimeError("offline"))
    )
    monkeypatch.setattr(
        main,
        "get_screenshot_suggestions",
        AsyncMock(return_value={"suggestions": [{"title": "T"}]}),
    )

    response = client.get("/screenshots/abc123/suggestions")

    assert response.status_code == 200
    assert response.json()["capture_status"] == "running"
    assert response.json()["status"] == "done"
    assert response.json()["suggestions"][0]["title"] == "T"
    main.get_capture_job.assert_awaited_once_with("abc123")


def test_list_screenshots_preserves_existing_response(client, record, monkeypatch):
    list_screenshots = AsyncMock(
        return_value=[{**record, "suggestions": [], "capture_suggestions": []}]
    )
    monkeypatch.setattr(main, "list_screenshots", list_screenshots)

    response = client.get("/screenshots?page=admin&viewport=desktop&since=2026")

    assert response.status_code == 200
    assert response.json() == {"items": [record]}
    list_screenshots.assert_awaited_once_with("admin", "desktop", "2026")


@pytest.fixture
def clio(monkeypatch):
    factory = MagicMock()
    factory.return_value.__aenter__.return_value.get = AsyncMock()
    monkeypatch.setattr(store.httpx, "AsyncClient", factory)
    monkeypatch.setattr(store.settings, "clio_svc_url", "http://clio/")
    monkeypatch.setattr(
        store, "correlation_headers", lambda: {"x-correlation-id": "test"}
    )
    return factory


def test_store_reads_suggestions_without_app_field(clio):
    get = clio.return_value.__aenter__.return_value.get
    item = {"id": "abc", "status": "done", "suggestions": []}
    get.return_value = httpx.Response(
        200, json={"item": {"app": "screenshot-suggestions", **item}}
    )

    assert asyncio.run(store.get_screenshot_suggestions(" abc ")) == item
    clio.assert_called_once_with(timeout=10.0)
    get.assert_awaited_once_with(
        "http://clio/vimal/item/screenshot-suggestions",
        params={"id": "abc"},
        headers={"x-correlation-id": "test"},
    )


@pytest.mark.parametrize(
    ("status_code", "body"), [(404, {}), (200, {}), (200, {"item": []})]
)
def test_store_returns_none_when_item_is_missing_or_invalid(clio, status_code, body):
    clio.return_value.__aenter__.return_value.get.return_value = httpx.Response(
        status_code, json=body
    )

    assert asyncio.run(store.get_screenshot_suggestions("abc")) is None


@pytest.mark.parametrize("transport", [False, True])
def test_store_fails_soft_and_logs(clio, caplog, transport):
    get = clio.return_value.__aenter__.return_value.get
    if transport:
        get.side_effect = httpx.ConnectError("offline")
        message = "clio get screenshot suggestions failed: offline"
    else:
        get.return_value = httpx.Response(500)
        message = "clio get screenshot suggestions returned 500"

    assert asyncio.run(store.get_screenshot_suggestions("abc")) is None
    assert any(
        entry.levelname == "WARNING" and entry.getMessage() == message
        for entry in caplog.records
    )


def test_store_skips_http_for_blank_id(clio):
    assert asyncio.run(store.get_screenshot_suggestions("  ")) is None
    clio.assert_not_called()
