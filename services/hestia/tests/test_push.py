"""Tests for web-push subscription + VAPID key management."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from config import settings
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


def test_custom_notification_request_accepts_optional_message_id():
    """Parse a supplied message ID and default an omitted one to None."""
    request = CustomNotificationRequest(
        title="T", body="B", url=None, message_id="msg-1"
    )
    assert request.message_id == "msg-1"
    assert CustomNotificationRequest(title="T", body="B").message_id is None


def test_push_send_accepts_service_key(client, monkeypatch, _cognito_configured):
    """Accept service-key auth even when Cognito is configured."""
    monkeypatch.setattr(settings, "api_key", "svc-key")
    with (
        patch("sophia_routes.send_notification", new=AsyncMock(return_value={})) as send,
        patch(
            "sophia_routes.record_notification",
            new=AsyncMock(return_value={"id": "ntf:1"}),
        ) as record,
    ):
        response = client.post(
            "/push/send",
            headers={"X-API-Key": settings.api_key},
            json={"title": "T", "body": "B", "message_id": "msg-1"},
        )

    assert response.status_code == 200
    send.assert_awaited_once_with("T", "B", None)
    record.assert_awaited_once_with("T", "B", "angelos")


def test_push_send_accepts_admin_token(client, admin_headers):
    """Keep Bearer-token access and record the admin's identity."""
    with (
        patch("sophia_routes.send_notification", new=AsyncMock(return_value={})),
        patch(
            "sophia_routes.record_notification",
            new=AsyncMock(return_value={"id": "ntf:1"}),
        ) as record,
    ):
        response = client.post(
            "/push/send", headers=admin_headers, json={"title": "T", "body": "B"}
        )

    assert response.status_code == 200
    record.assert_awaited_once_with("T", "B", "vimal.webs@gmail.com")


def test_push_send_requires_auth(client, _cognito_configured):
    """Reject missing credentials when Cognito is configured."""
    response = client.post("/push/send", json={"title": "T", "body": "B"})

    assert response.status_code == 401
