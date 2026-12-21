import asyncio
from unittest.mock import AsyncMock, patch

import httpx
import pytest
import store


@pytest.fixture
def clio_post(monkeypatch):
    monkeypatch.setattr(store.settings, "clio_svc_url", "http://clio/")
    monkeypatch.setattr(
        store, "correlation_headers", lambda: {"X-Correlation-ID": "test-correlation"}
    )
    with patch("store.httpx.AsyncClient") as client:
        post = AsyncMock()
        client.return_value.__aenter__.return_value.post = post
        yield post


@pytest.mark.parametrize(
    ("filters", "expected_ids"),
    [
        ({}, ["ca7963d34baf", "settings.png", "2804b3d881d7", "dashboard.png"]),
        ({"page": "dashboard"}, ["ca7963d34baf", "2804b3d881d7", "dashboard.png"]),
        ({"viewport": "desktop"}, ["ca7963d34baf", "dashboard.png"]),
        ({"since": "2026-12-01"}, ["ca7963d34baf", "settings.png", "2804b3d881d7"]),
        (
            {"page": "dashboard", "viewport": "desktop", "since": "2026-12-01"},
            ["ca7963d34baf"],
        ),
    ],
)
def test_list_screenshots_handles_clio_query_results(clio_post, filters, expected_ids):
    items = [
        {
            "app": "screenshots",
            "id": screenshot_id,
            "source_url": f"https://example.test/{page}",
            "viewport": viewport,
            "created_at": created_at,
        }
        for screenshot_id, page, viewport, created_at in [
            ("dashboard.png", "dashboard", "desktop", "2026-11-30T12:00:00Z"),
            ("ca7963d34baf", "Dashboard", "Desktop", "2026-12-03T12:00:00Z"),
            ("2804b3d881d7", "dashboard", "mobile", "2026-12-01T12:00:00Z"),
            ("settings.png", "settings", "mobile", "2026-12-02T12:00:00Z"),
        ]
    ]
    clio_post.return_value = httpx.Response(200, json={"items": items})

    result = asyncio.run(store.list_screenshots(**filters))

    assert [item["id"] for item in result] == expected_ids
    assert all("app" not in item for item in result)
    clio_post.assert_awaited_once_with(
        "http://clio/vimal/scan",
        json={
            "filter_expression": "#app = :app_val",
            "expression_attr_names": {"#app": "app"},
            "expression_attr_values": {":app_val": "screenshots"},
            "limit": 200,
        },
        headers={"X-Correlation-ID": "test-correlation"},
    )


def test_list_screenshots_clio_error_returns_empty(clio_post):
    clio_post.return_value = httpx.Response(503)
    assert asyncio.run(store.list_screenshots()) == []

    clio_post.side_effect = httpx.ConnectError("Clio unavailable")
    assert asyncio.run(store.list_screenshots()) == []
