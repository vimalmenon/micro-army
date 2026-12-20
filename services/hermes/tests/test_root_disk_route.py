import asyncio
import logging
from collections import namedtuple
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

import disk_hygiene
import main

client = TestClient(main.app)
DiskUsage = namedtuple("DiskUsage", "total used free")


@pytest.mark.parametrize("route", ["/root-disk", "/root-disk/check"])
def test_root_disk_route_uses_defaults(route):
    helper = AsyncMock(return_value={"usage": 72.5, "alert": False})
    with patch.object(disk_hygiene, "check_root_disk", helper):
        response = client.post(route, json={})

    assert response.status_code == 200
    assert response.json() == {"usage": 72.5, "alert": False, "error": None}
    helper.assert_awaited_once_with(path="/", threshold_percent=80.0)


def test_root_disk_route_passes_request_parameters():
    helper = MagicMock(return_value={"usage": 81.0, "alert": True})
    with patch.object(disk_hygiene, "check_root_disk", helper):
        response = client.post(
            "/root-disk", json={"path": "/data", "threshold_percent": 75}
        )

    assert response.status_code == 200
    assert response.json() == {"usage": 81.0, "alert": True, "error": None}
    helper.assert_called_once_with(path="/data", threshold_percent=75)


def test_root_disk_route_alias_accepts_no_body_and_uses_main_patch():
    helper = AsyncMock(return_value={"usage": 60.0, "alert": False})
    with patch.object(main, "check_root_disk", helper):
        response = client.post("/disk/check")

    assert response.status_code == 200
    assert response.json() == {"usage": 60.0, "alert": False, "error": None}
    helper.assert_awaited_once_with(path="/", threshold_percent=80.0)


def test_root_disk_route_fails_soft(caplog):
    helper = AsyncMock(side_effect=RuntimeError("df failed"))
    with (
        patch.object(disk_hygiene, "check_root_disk", helper),
        caplog.at_level(logging.ERROR, logger=main.__name__),
    ):
        response = client.post("/disk-check", json={})

    assert response.status_code == 200
    assert response.json() == {"usage": 0.0, "alert": False, "error": "df failed"}
    assert (main.__name__, logging.ERROR, "Root disk check failed: df failed") in (
        caplog.record_tuples
    )


@pytest.mark.parametrize(
    "result, usage, alert, error",
    [
        ((104, True), 100.0, True, None),
        (SimpleNamespace(usage=-5, alert=False), 0.0, False, None),
        (80, 80.0, True, None),
        ({"error": "unavailable"}, 0.0, False, "unavailable"),
    ],
)
def test_root_disk_result_conversion(result, usage, alert, error):
    with patch.object(main, "check_root_disk", return_value=result):
        response = asyncio.run(main._run_root_disk_check())

    assert response.model_dump() == {"usage": usage, "alert": alert, "error": error}


@pytest.mark.parametrize(
    "helper, usage",
    [(lambda path: (len(path), False), 5.0), (lambda: (30, False), 30.0)],
)
def test_root_disk_retries_helpers_with_fewer_parameters(helper, usage):
    with patch.object(main, "check_root_disk", helper):
        response = asyncio.run(
            main._run_root_disk_check(main.RootDiskCheckRequest(path="/data"))
        )

    assert response.model_dump() == {"usage": usage, "alert": False, "error": None}


@pytest.mark.parametrize(
    "disk_usage, usage, alert",
    [
        (DiskUsage(total=100, used=79, free=21), 79.0, False),
        (DiskUsage(total=100, used=81, free=19), 81.0, True),
        (DiskUsage(total=100_000, used=79_999, free=20_001), 80.0, True),
        (DiskUsage(total=0, used=0, free=0), 0.0, False),
    ],
)
def test_check_root_disk_usage(monkeypatch, disk_usage, usage, alert):
    mock_disk_usage = MagicMock(return_value=disk_usage)
    monkeypatch.setattr(disk_hygiene.shutil, "disk_usage", mock_disk_usage)

    assert disk_hygiene.check_root_disk("/data") == {"usage": usage, "alert": alert}
    mock_disk_usage.assert_called_once_with("/data")
