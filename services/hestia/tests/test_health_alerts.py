import asyncio
from unittest.mock import AsyncMock, patch

from athena_client import UpstreamError
from service_health import ServiceStatus

from health_alerts import check_and_notify


def test_all_up_no_push():
    services = [ServiceStatus(name="atlas", status="up")]

    with (
        patch("health_alerts.check_all_services", new=AsyncMock(return_value=services)),
        patch("health_alerts.get_item", new=AsyncMock(return_value=None)),
        patch("health_alerts.send_notification", new=AsyncMock()) as send,
        patch("health_alerts.put_item", new=AsyncMock()) as put,
    ):
        result = asyncio.run(check_and_notify())

    send.assert_not_awaited()
    put.assert_not_awaited()
    assert result["pushed"] == 0
    assert result["new_degraded"] == []
    assert result["recovered"] == []


def test_new_degradation_pushes_and_persists():
    services = [
        ServiceStatus(name="atlas", status="up"),
        ServiceStatus(name="iris", status="down", error="Connection timed out"),
    ]

    with (
        patch("health_alerts.check_all_services", new=AsyncMock(return_value=services)),
        patch("health_alerts.get_item", new=AsyncMock(return_value=None)),
        patch("health_alerts.send_notification", new=AsyncMock()) as send,
        patch("health_alerts.put_item", new=AsyncMock()) as put,
    ):
        result = asyncio.run(check_and_notify())

    send.assert_awaited_once()
    assert "iris" in send.await_args.args[0]
    assert "down" in send.await_args.args[0]
    put.assert_awaited_once()
    assert put.await_args.kwargs["degraded"] == ["iris"]
    assert result["pushed"] == 1
    assert result["new_degraded"] == ["iris"]


def test_already_known_degradation_no_push():
    services = [ServiceStatus(name="iris", status="down")]

    with (
        patch("health_alerts.check_all_services", new=AsyncMock(return_value=services)),
        patch(
            "health_alerts.get_item",
            new=AsyncMock(return_value={"degraded": ["iris"]}),
        ),
        patch("health_alerts.send_notification", new=AsyncMock()) as send,
        patch("health_alerts.put_item", new=AsyncMock()) as put,
    ):
        result = asyncio.run(check_and_notify())

    send.assert_not_awaited()
    put.assert_not_awaited()
    assert result["pushed"] == 0


def test_recovery_pushes_and_clears():
    services = [ServiceStatus(name="iris", status="up")]

    with (
        patch("health_alerts.check_all_services", new=AsyncMock(return_value=services)),
        patch(
            "health_alerts.get_item",
            new=AsyncMock(return_value={"degraded": ["iris"]}),
        ),
        patch("health_alerts.send_notification", new=AsyncMock()) as send,
        patch("health_alerts.put_item", new=AsyncMock()) as put,
    ):
        result = asyncio.run(check_and_notify())

    send.assert_awaited_once()
    assert "recovered" in send.await_args.args[0]
    assert "iris" in send.await_args.args[0]
    put.assert_awaited_once()
    assert put.await_args.kwargs["degraded"] == []
    assert result["pushed"] == 1
    assert result["recovered"] == ["iris"]


def test_push_failure_fails_soft():
    services = [ServiceStatus(name="iris", status="down")]

    with (
        patch("health_alerts.check_all_services", new=AsyncMock(return_value=services)),
        patch("health_alerts.get_item", new=AsyncMock(return_value=None)),
        patch(
            "health_alerts.send_notification",
            new=AsyncMock(side_effect=RuntimeError("boom")),
        ),
        patch("health_alerts.put_item", new=AsyncMock()) as put,
    ):
        result = asyncio.run(check_and_notify())

    assert result["pushed"] == 0
    put.assert_awaited_once()


def test_save_failure_fails_soft():
    services = [ServiceStatus(name="iris", status="down")]

    with (
        patch("health_alerts.check_all_services", new=AsyncMock(return_value=services)),
        patch("health_alerts.get_item", new=AsyncMock(return_value=None)),
        patch("health_alerts.send_notification", new=AsyncMock()),
        patch(
            "health_alerts.put_item",
            new=AsyncMock(side_effect=UpstreamError("clio down")),
        ),
    ):
        result = asyncio.run(check_and_notify())

    assert result["new_degraded"] == ["iris"]
