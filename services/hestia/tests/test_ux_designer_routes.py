from unittest.mock import AsyncMock

import pytest
from athena_client import UpstreamError
from src import main

COVERAGE_PATH = "/api/v1/ux/coverage"


def test_admin_ux_coverage_proxies_profile(client, admin_headers, monkeypatch):
    report = {
        "profile": "admin",
        "viewports": [
            {"name": "desktop", "width": 1440, "height": 900},
            {"name": "mobile", "width": 390, "height": 844},
        ],
        "viewport_names": ["desktop", "mobile"],
        "screens": [
            {
                "screen": "Dashboard",
                "screen_id": "dashboard",
                "scene": "dashboard",
                "source_url": "https://example.com/dashboard",
                "viewports": {"desktop": True, "mobile": False},
                "missing_viewports": ["mobile"],
                "captures": {"desktop": {"id": "shot-1"}},
            }
        ],
        "total_screens": 1,
        "total_viewports": 2,
        "total_cells": 2,
        "captured_cells": 1,
        "missing_cells": 1,
        "coverage_pct": 50.0,
        "missing_by_viewport": {"mobile": ["dashboard"]},
        "missing_screens_by_viewport": {"mobile": ["dashboard"]},
        "captured_by_viewport": {"desktop": 1, "mobile": 0},
        "missing_viewports": [
            {
                "screen": "Dashboard",
                "screen_id": "dashboard",
                "source_url": "https://example.com/dashboard",
                "missing_viewports": ["mobile"],
            }
        ],
        "complete": False,
    }
    coverage = AsyncMock(return_value=report)
    monkeypatch.setattr(main, "get_viewport_coverage", coverage)

    response = client.get(
        COVERAGE_PATH, headers=admin_headers, params={"profile": " admin "}
    )

    assert response.status_code == 200
    assert response.json() == report
    coverage.assert_awaited_once_with("admin")


@pytest.mark.parametrize(
    ("error", "status"),
    [(ValueError("invalid profile"), 400), (UpstreamError("Argus unavailable"), 502)],
)
def test_ux_coverage_error(client, admin_headers, monkeypatch, error, status):
    monkeypatch.setattr(main, "get_viewport_coverage", AsyncMock(side_effect=error))
    response = client.get(
        COVERAGE_PATH, headers=admin_headers, params={"profile": "admin"}
    )
    assert response.status_code == status
    assert response.json() == {"detail": str(error)}


def test_ux_coverage_requires_profile(client, admin_headers, monkeypatch):
    coverage = AsyncMock()
    monkeypatch.setattr(main, "get_viewport_coverage", coverage)

    assert client.get(COVERAGE_PATH, headers=admin_headers).status_code == 422
    coverage.assert_not_awaited()


def test_ux_coverage_requires_admin(client, non_admin_headers, monkeypatch):
    coverage = AsyncMock()
    monkeypatch.setattr(main, "get_viewport_coverage", coverage)
    params = {"profile": "admin"}

    assert client.get(COVERAGE_PATH, params=params).status_code == 401
    assert (
        client.get(COVERAGE_PATH, headers=non_admin_headers, params=params).status_code
        == 403
    )
    coverage.assert_not_awaited()
