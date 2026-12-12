"""Tests for web-push subscription + VAPID key management."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pydantic import ValidationError

from push import (
    delete_notification,
    delete_subscription,
    generate_vapid_keys,
    get_vapid_keys,
    get_vapid_public_key,
    list_notifications,
    list_subscriptions,
    record_notification,
    save_subscription,
    send_notification,
    send_test_notification,
)

from pywebpush import WebPushException
from sophia_models import CustomNotificationRequest


def test_generate_vapid_keys():
    keys = generate_vapid_keys()

    assert isinstance(keys["private_key"], str)
    assert isinstance(keys["public_key"], str)
    assert keys["private_key"]
    assert keys["public_key"]
    assert keys["private_key"] != keys["public_key"]

    for value in keys.values():
        assert "=" not in value
        assert "+" not in value
        assert "/" not in value


def test_get_vapid_keys_persists_on_first_use():
    with (
        patch("push.get_item", new=AsyncMock(return_value=None)),
        patch("push.put_item", new=AsyncMock()) as put,
    ):
        keys = asyncio.run(get_vapid_keys())

    assert keys["private_key"]
    assert keys["public_key"]
    put.assert_awaited_once_with(
        "push",
        "vapid",
        private_key=keys["private_key"],
        public_key=keys["public_key"],
    )


def test_get_vapid_keys_reuses_existing():
    existing = {"private_key": "p", "public_key": "u"}

    with (
        patch("push.get_item", new=AsyncMock(return_value=existing)),
        patch("push.put_item", new=AsyncMock()) as put,
    ):
        assert asyncio.run(get_vapid_keys()) == existing

    put.assert_not_awaited()


def test_get_vapid_public_key():
    with patch(
        "push.get_vapid_keys",
        new=AsyncMock(return_value={"private_key": "p", "public_key": "u"}),
    ):
        assert asyncio.run(get_vapid_public_key()) == "u"


def test_save_subscription_dedupes_by_endpoint():
    put = AsyncMock()

    with patch("push.put_item", new=put):
        first = asyncio.run(
            save_subscription("https://example.com/push", "p256dh", "auth")
        )
        second = asyncio.run(
            save_subscription("https://example.com/push", "p256dh", "auth")
        )

    assert first["id"].startswith("sub:")
    assert first["id"] == second["id"]


def test_list_subscriptions_maps_and_sorts():
    items = [
        {
            "id": "sub:old",
            "endpoint": "https://old.example",
            "p256dh": "old-p256dh",
            "auth": "old-auth",
            "created_at": "2026-01-01T00:00:00+00:00",
            "user_agent": "old-agent",
        },
        {
            "id": "sub:new",
            "endpoint": "https://new.example",
            "p256dh": "new-p256dh",
            "auth": "new-auth",
            "created_at": "2026-02-01T00:00:00+00:00",
            "user_agent": "new-agent",
        },
    ]

    with patch("push.query_items", new=AsyncMock(return_value=items)):
        result = asyncio.run(list_subscriptions())

    assert result == [
        {
            "id": "sub:new",
            "endpoint": "https://new.example",
            "created_at": "2026-02-01T00:00:00+00:00",
            "user_agent": "new-agent",
        },
        {
            "id": "sub:old",
            "endpoint": "https://old.example",
            "created_at": "2026-01-01T00:00:00+00:00",
            "user_agent": "old-agent",
        },
    ]


def test_delete_subscription():
    mock_resp = MagicMock()
    mock_resp.status_code = 200

    with patch("push.httpx.AsyncClient") as mock_client:
        mock_client.return_value.__aenter__.return_value.delete = AsyncMock(
            return_value=mock_resp
        )
        assert asyncio.run(delete_subscription("sub:x")) is True

        mock_resp.status_code = 404
        assert asyncio.run(delete_subscription("sub:x")) is False


def test_delete_notification():
    mock_resp = MagicMock()
    mock_resp.status_code = 200

    with patch("push.httpx.AsyncClient") as mock_client:
        mock_client.return_value.__aenter__.return_value.delete = AsyncMock(
            return_value=mock_resp
        )
        assert asyncio.run(delete_notification("ntf:x")) is True

        mock_resp.status_code = 404
        assert asyncio.run(delete_notification("ntf:x")) is False


def test_send_notification_sends_to_all_subscriptions():
    subscriptions = [
        {
            "endpoint": "https://push.example/one",
            "p256dh": "p256dh-one",
            "auth": "auth-one",
        },
        {
            "endpoint": "https://push.example/two",
            "p256dh": "p256dh-two",
            "auth": "auth-two",
        },
    ]

    with (
        patch("push.query_items", new=AsyncMock(return_value=subscriptions)),
        patch(
            "push.get_vapid_keys",
            new=AsyncMock(return_value={"private_key": "p", "public_key": "u"}),
        ),
        patch("push.webpush", new=MagicMock()) as webpush_mock,
    ):
        result = asyncio.run(send_notification("Title", "Body"))

    assert result["sent"] == 2
    assert result["failed"] == 0
    assert webpush_mock.call_count == 2
    assert webpush_mock.call_args_list[0].kwargs["vapid_private_key"] == "p"
    assert webpush_mock.call_args_list[1].kwargs["vapid_private_key"] == "p"
    assert webpush_mock.call_args_list[0].kwargs["subscription_info"] == {
        "endpoint": "https://push.example/one",
        "keys": {"p256dh": "p256dh-one", "auth": "auth-one"},
    }


def test_send_notification_no_subscriptions():
    with patch("push.query_items", new=AsyncMock(return_value=[])):
        result = asyncio.run(send_notification("Title", "Body"))

    assert result == {"sent": 0, "failed": 0, "results": []}


def test_send_notification_fails_soft_on_webpush_exception():
    subscription = {
        "endpoint": "https://push.example/expired",
        "p256dh": "p256dh",
        "auth": "auth",
    }

    with (
        patch("push.query_items", new=AsyncMock(return_value=[subscription])),
        patch(
            "push.get_vapid_keys",
            new=AsyncMock(return_value={"private_key": "p", "public_key": "u"}),
        ),
        patch(
            "push.webpush",
            new=MagicMock(side_effect=WebPushException("expired")),
        ),
    ):
        result = asyncio.run(send_notification("Title", "Body"))

    assert result["sent"] == 0
    assert result["failed"] == 1
    assert result["results"][0]["ok"] is False
    assert "expired" in result["results"][0]["error"]


def test_send_test_notification_uses_defaults():
    with patch("push.send_notification", new=AsyncMock()) as send:
        asyncio.run(send_test_notification())

    send.assert_awaited_once_with(
        "Complete Automate — Test notification",
        "This is a test notification from the admin console. You're all set!",
    )


def test_record_notification_persists():
    with patch("push.put_item", new=AsyncMock()) as put:
        result = asyncio.run(record_notification("T", "B", "admin"))

    assert result["id"].startswith("ntf:")
    assert result["title"] == "T"
    assert result["body"] == "B"
    assert result["sender"] == "admin"
    assert isinstance(result["created_at"], str)
    put.assert_awaited_once_with(
        "notifications",
        result["id"],
        title="T",
        body="B",
        sender="admin",
        created_at=result["created_at"],
    )


def test_list_notifications_maps_sorts_and_limits():
    items = [
        {
            "id": "ntf:old",
            "title": "Old",
            "body": "Old body",
            "sender": "admin",
            "created_at": "2026-01-01T00:00:00+00:00",
            "extra": "ignored",
        },
        {
            "id": "ntf:new",
            "title": "New",
            "created_at": "2026-02-01T00:00:00+00:00",
        },
        {
            "id": "ntf:middle",
            "body": "Middle body",
            "sender": "operator",
            "created_at": "2026-01-15T00:00:00+00:00",
        },
    ]

    with patch("push.query_items", new=AsyncMock(return_value=items)):
        result = asyncio.run(list_notifications(limit=2))

    assert result == [
        {
            "id": "ntf:new",
            "title": "New",
            "body": "",
            "sender": "",
            "created_at": "2026-02-01T00:00:00+00:00",
        },
        {
            "id": "ntf:middle",
            "title": "",
            "body": "Middle body",
            "sender": "operator",
            "created_at": "2026-01-15T00:00:00+00:00",
        },
    ]


def test_custom_notification_request_rejects_whitespace():
    with pytest.raises(ValidationError):
        CustomNotificationRequest(title="   ", body="ok")

    with pytest.raises(ValidationError):
        CustomNotificationRequest(title="ok", body="   ")

    request = CustomNotificationRequest(title="ok", body="hello")
    assert request.title == "ok"
    assert request.body == "hello"


def test_custom_notification_request_enforces_max_length():
    with pytest.raises(ValidationError):
        CustomNotificationRequest(title="Title", body="x" * 1001)
