import asyncio
from unittest.mock import AsyncMock, patch

from athena_client import UpstreamError
from health_alerts import check_and_notify
from service_health import ServiceStatus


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


from config import settings
from health_alerts import check_self_health_and_notify


def test_self_health_disabled_flag():
    with (
        patch.object(settings, "self_monitor_enabled", False),
        patch(
            "health_alerts.get_self_health", new_callable=AsyncMock
        ) as get_self_health,
        patch(
            "health_alerts.send_notification", new_callable=AsyncMock
        ) as send_notification,
    ):
        result = asyncio.run(check_self_health_and_notify())

    assert result["enabled"] is False
    get_self_health.assert_not_awaited()
    send_notification.assert_not_awaited()


def test_self_health_all_healthy_no_push():
    with (
        patch.object(settings, "self_monitor_enabled", True),
        patch(
            "health_alerts.get_self_health",
            new_callable=AsyncMock,
            return_value={
                "status": "healthy",
                "metrics": [
                    {"key": "uptime", "status": "healthy"},
                    {"key": "latency", "status": "healthy"},
                ],
            },
        ),
        patch("health_alerts.get_item", new_callable=AsyncMock, return_value=None),
        patch(
            "health_alerts.send_notification", new_callable=AsyncMock
        ) as send_notification,
        patch("health_alerts.put_item", new_callable=AsyncMock) as put_item,
    ):
        result = asyncio.run(check_self_health_and_notify())

    assert result["pushed"] == 0
    assert result["new"] == []
    assert result["recovered"] == []
    send_notification.assert_not_awaited()
    put_item.assert_not_awaited()


def test_self_health_new_degradation_pushes_and_persists():
    with (
        patch.object(settings, "self_monitor_enabled", True),
        patch(
            "health_alerts.get_self_health",
            new_callable=AsyncMock,
            return_value={
                "status": "degraded",
                "metrics": [{"key": "latency", "status": "critical"}],
            },
        ),
        patch("health_alerts.get_item", new_callable=AsyncMock, return_value=None),
        patch(
            "health_alerts.send_notification", new_callable=AsyncMock
        ) as send_notification,
        patch("health_alerts.put_item", new_callable=AsyncMock) as put_item,
    ):
        result = asyncio.run(check_self_health_and_notify())

    assert result["new"] == ["latency"]
    assert result["pushed"] >= 1
    send_notification.assert_awaited_once()
    assert "latency" in str(send_notification.await_args.args).lower()
    assert "critical" in str(send_notification.await_args.args).lower()
    put_item.assert_awaited_once()
    assert put_item.await_args.kwargs["states"] == {"latency": "critical"}


def test_self_health_escalation_warning_to_critical():
    with (
        patch.object(settings, "self_monitor_enabled", True),
        patch(
            "health_alerts.get_self_health",
            new_callable=AsyncMock,
            return_value={
                "status": "degraded",
                "metrics": [{"key": "latency", "status": "critical"}],
            },
        ),
        patch(
            "health_alerts.get_item",
            new_callable=AsyncMock,
            return_value={"states": {"latency": "warning"}},
        ),
        patch(
            "health_alerts.send_notification", new_callable=AsyncMock
        ) as send_notification,
        patch("health_alerts.put_item", new_callable=AsyncMock) as put_item,
    ):
        result = asyncio.run(check_self_health_and_notify())

    assert result["new"] == ["latency"]
    assert result["pushed"] >= 1
    send_notification.assert_awaited_once()
    put_item.assert_awaited_once()
    assert put_item.await_args.kwargs["states"] == {"latency": "critical"}


def test_self_health_recovery_pushes_when_enabled():
    with (
        patch.object(settings, "self_monitor_enabled", True),
        patch.object(settings, "self_monitor_notify_recovered", True),
        patch(
            "health_alerts.get_self_health",
            new_callable=AsyncMock,
            return_value={
                "status": "healthy",
                "metrics": [{"key": "latency", "status": "healthy"}],
            },
        ),
        patch(
            "health_alerts.get_item",
            new_callable=AsyncMock,
            return_value={"states": {"latency": "critical"}},
        ),
        patch(
            "health_alerts.send_notification", new_callable=AsyncMock
        ) as send_notification,
        patch("health_alerts.put_item", new_callable=AsyncMock) as put_item,
    ):
        result = asyncio.run(check_self_health_and_notify())

    assert result["recovered"] == ["latency"]
    send_notification.assert_awaited_once()
    assert "recovered" in str(send_notification.await_args.args).lower()
    assert "latency" in str(send_notification.await_args.args).lower()
    put_item.assert_awaited_once()
    assert put_item.await_args.kwargs["states"] == {}


def test_self_health_recovery_suppressed_when_disabled():
    with (
        patch.object(settings, "self_monitor_enabled", True),
        patch.object(settings, "self_monitor_notify_recovered", False),
        patch(
            "health_alerts.get_self_health",
            new_callable=AsyncMock,
            return_value={
                "status": "healthy",
                "metrics": [{"key": "latency", "status": "healthy"}],
            },
        ),
        patch(
            "health_alerts.get_item",
            new_callable=AsyncMock,
            return_value={"states": {"latency": "critical"}},
        ),
        patch(
            "health_alerts.send_notification", new_callable=AsyncMock
        ) as send_notification,
        patch("health_alerts.put_item", new_callable=AsyncMock) as put_item,
    ):
        result = asyncio.run(check_self_health_and_notify())

    assert result["recovered"] == ["latency"]
    send_notification.assert_not_awaited()
    put_item.assert_awaited_once()
    assert put_item.await_args.kwargs["states"] == {}


def test_self_health_failsoft_on_error():
    with (
        patch.object(settings, "self_monitor_enabled", True),
        patch(
            "health_alerts.get_self_health",
            new_callable=AsyncMock,
            side_effect=RuntimeError("health check failed"),
        ),
    ):
        result = asyncio.run(check_self_health_and_notify())

    assert result["enabled"] is True
    assert result["error"] == "health check failed"
