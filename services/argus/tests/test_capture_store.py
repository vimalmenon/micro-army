import asyncio
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
import store


@pytest.fixture
def clio(monkeypatch):
    factory = MagicMock()
    monkeypatch.setattr(store.httpx, "AsyncClient", factory)
    monkeypatch.setattr(store.settings, "clio_svc_url", "http://clio/")
    monkeypatch.setattr(
        store, "correlation_headers", lambda: {"x-correlation-id": "test"}
    )
    return factory


def test_save_screenshot_persists_capture_metadata(clio):
    client = clio.return_value.__aenter__.return_value
    client.post = AsyncMock(return_value=httpx.Response(200))
    result = asyncio.run(
        store.save_screenshot(
            "reference",
            "admin",
            "admin",
            source_url="https://example.com",
            screenshot_id="abc",
            capture_status="pending",
            capture_job="capture-abc",
        )
    )

    assert result["id"] == "abc"
    assert result["capture_status"] == "pending"
    assert result["capture_job"] == "capture-abc"
    assert result["capture_error"] is None
    assert "app" not in result
    clio.assert_called_once_with(timeout=10.0)
    client.post.assert_awaited_once_with(
        "http://clio/vimal/item",
        json={"app": "screenshots", **result},
        headers={"x-correlation-id": "test"},
    )


def test_update_screenshot_sets_values_and_removes_cleared_fields(clio):
    client = clio.return_value.__aenter__.return_value
    item = {"id": "abc", "capture_status": "done", "url": "http://x"}
    client.put = AsyncMock(
        return_value=httpx.Response(200, json={"item": {"app": "screenshots", **item}})
    )
    result = asyncio.run(
        store.update_screenshot(
            "abc", {"capture_status": "done", "capture_error": None, "url": "http://x"}
        )
    )

    assert result == item
    clio.assert_called_once_with(timeout=10.0)
    client.put.assert_awaited_once_with(
        "http://clio/vimal/item",
        json={
            "key": {"app": "screenshots", "id": "abc"},
            "update_expression": "SET #f0 = :v0, #f2 = :v2 REMOVE #r1",
            "expression_attr_names": {
                "#f0": "capture_status",
                "#r1": "capture_error",
                "#f2": "url",
            },
            "expression_attr_values": {":v0": "done", ":v2": "http://x"},
        },
        headers={"x-correlation-id": "test"},
    )


def test_update_screenshot_handles_remove_only_and_missing_response_item(clio):
    client = clio.return_value.__aenter__.return_value
    client.put = AsyncMock(return_value=httpx.Response(200, json={}))

    assert asyncio.run(store.update_screenshot("abc", {"capture_error": None})) == {
        "id": "abc"
    }
    payload = client.put.await_args.kwargs["json"]
    assert payload["update_expression"] == "REMOVE #r0"
    assert payload["expression_attr_names"] == {"#r0": "capture_error"}
    assert payload["expression_attr_values"] == {}


@pytest.mark.parametrize("failure", ["http", "transport"])
def test_update_screenshot_fails_soft_and_logs(clio, caplog, failure):
    client = clio.return_value.__aenter__.return_value
    client.put = AsyncMock()
    if failure == "http":
        client.put.return_value = httpx.Response(503, text="unavailable")
        message = "clio update screenshot returned 503: unavailable"
    else:
        client.put.side_effect = httpx.ConnectError("unavailable")
        message = "failed to update screenshot abc: unavailable"

    assert (
        asyncio.run(store.update_screenshot("abc", {"capture_status": "done"})) is None
    )
    assert message in caplog.text


def test_update_screenshot_with_no_fields_skips_http(clio):
    assert asyncio.run(store.update_screenshot("abc", {})) is None
    clio.assert_not_called()
