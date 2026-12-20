import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import health_alerts


def test_root_disk_alert_at_81_percent_emits_through_health_alert_push():
    alert = {"usage": 81.0, "alert": True, "threshold_percent": 80.0}
    with (
        patch.object(health_alerts, "check_root_disk_usage", return_value=alert),
        patch.object(health_alerts, "send_notification", new=AsyncMock()) as send,
    ):
        result = asyncio.run(health_alerts.check_root_disk_and_notify())

    send.assert_awaited_once()
    title, body, url = send.await_args.args
    assert "root disk" in title.lower()
    assert "81.0%" in title
    assert url == health_alerts.ADMIN_URL
    assert "80.0" in body or "80" in body
    assert result["alert"] is True
    assert result["pushed"] == 1
    assert result["usage"] == 81.0


def test_root_disk_no_alert_at_79_percent_emits_nothing():
    with (
        patch.object(
            health_alerts,
            "check_root_disk_usage",
            return_value={"usage": 79.0, "alert": False, "threshold_percent": 80.0},
        ),
        patch.object(health_alerts, "send_notification", new=AsyncMock()) as send,
    ):
        result = asyncio.run(health_alerts.check_root_disk_and_notify())

    send.assert_not_awaited()
    assert result["alert"] is False
    assert result["pushed"] == 0
    assert result["usage"] == 79.0


def test_root_disk_uses_real_helper_and_existing_push_path():
    usage = MagicMock(total=1000, used=810, free=190)
    with (
        patch("self_health.shutil.disk_usage", return_value=usage),
        patch.object(health_alerts, "send_notification", new=AsyncMock()) as send,
    ):
        result = asyncio.run(health_alerts.check_root_disk_usage_and_notify())

    send.assert_awaited_once()
    assert result["alert"] is True
    assert result["usage"] == 81.0


def test_root_disk_alert_helper_failure_is_fail_soft():
    with (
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
    assert result["pushed"] == 0
    assert "disk probe failed" in result["error"]
