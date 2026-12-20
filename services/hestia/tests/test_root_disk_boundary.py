"""Threshold boundary and exception coverage for root-disk alerting."""

import asyncio
from collections import namedtuple
from unittest.mock import AsyncMock

import health_alerts
import self_health

DiskUsage = namedtuple("DiskUsage", "total used free")


def _usage(percent: float) -> DiskUsage:
    total = 1000
    used = int(total * percent / 100)
    return DiskUsage(total=total, used=used, free=total - used)


def test_79_percent_returns_no_alert_and_emits_nothing(monkeypatch):
    monkeypatch.setattr(self_health.shutil, "disk_usage", lambda path: _usage(79.0))
    send = AsyncMock()
    monkeypatch.setattr(health_alerts, "send_notification", send)

    async def fn():
        return await health_alerts.check_root_disk_and_notify()

    result = asyncio.run(fn())

    assert result["alert"] is False
    assert result["usage"] == 79.0
    assert result["pushed"] == 0
    send.assert_not_awaited()


def test_81_percent_emits_alert_through_existing_push_path(monkeypatch):
    monkeypatch.setattr(self_health.shutil, "disk_usage", lambda path: _usage(81.0))
    send = AsyncMock()
    monkeypatch.setattr(health_alerts, "send_notification", send)

    async def fn():
        return await health_alerts.check_root_disk_and_notify()

    result = asyncio.run(fn())

    assert result["alert"] is True
    assert result["usage"] == 81.0
    assert result["pushed"] == 1
    send.assert_awaited_once()
    assert "81.0%" in send.await_args.args[0]


def test_disk_usage_exception_fails_soft(monkeypatch):
    def boom(path):
        raise OSError("statvfs failed")

    monkeypatch.setattr(self_health.shutil, "disk_usage", boom)
    send = AsyncMock()
    monkeypatch.setattr(health_alerts, "send_notification", send)

    async def fn():
        return await health_alerts.check_root_disk_and_notify()

    result = asyncio.run(fn())

    assert result["alert"] is False
    assert result["pushed"] == 0
    assert "statvfs failed" in result["error"]
    send.assert_not_awaited()
