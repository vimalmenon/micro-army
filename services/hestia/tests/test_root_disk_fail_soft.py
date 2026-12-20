import asyncio
import logging
from collections import namedtuple
from unittest.mock import AsyncMock, patch

import pytest

import health_alerts
import self_health

DiskUsage = namedtuple("DiskUsage", "total used free")


@pytest.mark.parametrize(
    ("kwargs", "threshold"), [({}, 80.0), ({"threshold_percent": 75}, 75)]
)
def test_disk_probe_failure_preserves_threshold(kwargs, threshold, caplog):
    with (
        caplog.at_level(logging.ERROR),
        patch(
            "self_health.shutil.disk_usage", side_effect=OSError("disk probe failed")
        ),
    ):
        result = self_health.check_root_disk_usage(**kwargs)

    assert result["alert"] is False
    assert result["usage"] is None
    assert result["threshold_percent"] == threshold
    assert "disk probe failed" in result["error"]
    assert (
        "self_health",
        logging.ERROR,
        "Root disk usage check failed: disk probe failed",
    ) in caplog.record_tuples


def test_raising_disk_check_does_not_push(caplog):
    with (
        caplog.at_level(logging.ERROR),
        patch.object(
            health_alerts,
            "check_root_disk_usage",
            side_effect=RuntimeError("disk probe failed"),
        ),
        patch.object(health_alerts, "send_notification", new=AsyncMock()) as send,
    ):
        result = asyncio.run(health_alerts.check_root_disk_and_notify())

    send.assert_not_awaited()
    assert result["alert"] is False
    assert result["usage"] is None
    assert result["pushed"] == 0
    assert "disk probe failed" in result["error"]
    assert (
        "health_alerts",
        logging.ERROR,
        "Root disk usage alert check failed: disk probe failed",
    ) in caplog.record_tuples


def test_root_disk_push_failure_is_fail_soft(caplog):
    with (
        caplog.at_level(logging.ERROR),
        patch.object(
            health_alerts,
            "check_root_disk_usage",
            return_value={"usage": 81.0, "alert": True, "threshold_percent": 80.0},
        ),
        patch.object(
            health_alerts,
            "send_notification",
            new=AsyncMock(side_effect=RuntimeError("push down")),
        ) as send,
    ):
        result = asyncio.run(health_alerts.check_root_disk_and_notify())

    send.assert_awaited_once()
    assert result["alert"] is False
    assert result["usage"] == 81.0
    assert result["pushed"] == 0
    assert result["error"] == "Failed to push root disk alert"
    assert (
        "health_alerts",
        logging.ERROR,
        "Root disk usage alert push failed for 81.0% usage",
    ) in caplog.record_tuples


def test_real_disk_probe_failure_reaches_alert_result(caplog):
    with (
        caplog.at_level(logging.ERROR),
        patch("self_health.shutil.disk_usage", side_effect=OSError("boom")),
        patch.object(health_alerts, "send_notification", new=AsyncMock()) as send,
    ):
        result = asyncio.run(health_alerts.check_root_disk_and_notify())

    send.assert_not_awaited()
    assert result["alert"] is False
    assert result["usage"] is None
    assert result["pushed"] == 0
    assert "boom" in result["error"]
    assert (
        "self_health",
        logging.ERROR,
        "Root disk usage check failed: boom",
    ) in caplog.record_tuples


def test_real_disk_probe_still_pushes_alert():
    usage = DiskUsage(total=1000, used=810, free=190)
    with (
        patch("self_health.shutil.disk_usage", return_value=usage),
        patch.object(health_alerts, "send_notification", new=AsyncMock()) as send,
    ):
        result = asyncio.run(health_alerts.check_root_disk_and_notify())

    send.assert_awaited_once()
    assert result["alert"] is True
    assert result["usage"] == 81.0
    assert result["pushed"] == 1
