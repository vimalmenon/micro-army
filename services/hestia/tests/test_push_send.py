import asyncio
import logging
from unittest.mock import AsyncMock, patch

import pytest

import sophia_routes
from config import settings
from fastapi import HTTPException
from sophia_models import CustomNotificationRequest


@pytest.fixture(autouse=True)
def isolate_push_message_cache(monkeypatch):
    monkeypatch.setattr(sophia_routes, "_PUSH_MESSAGE_CACHE", {})


@pytest.fixture
def notification():
    return {
        "id": "ntf:svc",
        "title": "T",
        "body": "B",
        "sender": "angelos",
        "created_at": "2026-01-01T00:00:00+00:00",
    }


def test_push_send_rejects_without_service_key(client, _cognito_configured):
    response = client.post("/push/send", json={"title": "T", "body": "B"})

    assert response.status_code in (401, 403)


def test_push_send_accepts_service_key(
    client, monkeypatch, _cognito_configured, notification
):
    monkeypatch.setattr(settings, "api_key", "svc-key")
    with (
        patch.object(
            sophia_routes,
            "send_notification",
            AsyncMock(return_value={"sent": 1, "failed": 0, "results": []}),
        ) as send,
        patch.object(
            sophia_routes, "record_notification", AsyncMock(return_value=notification)
        ) as record,
    ):
        response = client.post(
            "/push/send",
            headers={"X-API-Key": "svc-key"},
            json={"title": "T", "body": "B"},
        )

    assert response.status_code == 200
    send.assert_awaited_once_with("T", "B", None)
    record.assert_awaited_once_with("T", "B", "angelos")


def test_duplicate_message_id_skips_second_send_via_asyncio_run(notification, caplog):
    body = CustomNotificationRequest(title="T", body="B", message_id="msg-dup")
    with (
        patch.object(
            sophia_routes,
            "send_notification",
            AsyncMock(return_value={"sent": 1, "failed": 0, "results": []}),
        ) as send,
        patch.object(
            sophia_routes, "record_notification", AsyncMock(return_value=notification)
        ) as record,
        caplog.at_level(logging.INFO, logger=sophia_routes.__name__),
    ):
        first = asyncio.run(sophia_routes.push_send_custom(body, claims=None))
        second = asyncio.run(sophia_routes.push_send_custom(body, claims=None))

    assert first.notification.id == second.notification.id == "ntf:svc"
    assert second == first
    send.assert_awaited_once()
    record.assert_awaited_once()
    assert "duplicate push message_id skipped: msg-dup" in caplog.messages


def test_sent_notification_appears_in_history(client, admin_headers, notification):
    stored = {**notification, "id": "ntf:hist"}
    with patch.object(
        sophia_routes, "list_notifications", AsyncMock(return_value=[stored])
    ):
        response = client.get("/push/history", headers=admin_headers)

    assert response.status_code == 200
    assert any(
        item["id"] == "ntf:hist" and item["title"] == "T" and item["body"] == "B"
        for item in response.json()["items"]
    )


def test_send_then_history_contains_recorded_notification(
    client, monkeypatch, admin_headers, _cognito_configured, notification
):
    monkeypatch.setattr(settings, "api_key", "svc-key")
    stored = {**notification, "id": "ntf:flow", "title": "Hello", "body": "World"}
    with (
        patch.object(
            sophia_routes,
            "send_notification",
            AsyncMock(return_value={"sent": 1, "failed": 0, "results": []}),
        ),
        patch.object(
            sophia_routes, "record_notification", AsyncMock(return_value=stored)
        ),
        patch.object(
            sophia_routes, "list_notifications", AsyncMock(return_value=[stored])
        ),
    ):
        sent = client.post(
            "/push/send",
            headers={"X-API-Key": "svc-key"},
            json={"title": "Hello", "body": "World"},
        )
        history = client.get("/push/history", headers=admin_headers)

    assert sent.status_code == history.status_code == 200
    assert sent.json()["notification"] == stored
    assert any(
        item["id"] == "ntf:flow" and item["title"] == "Hello"
        for item in history.json()["items"]
    )


def test_require_admin_or_internal_service_key_via_asyncio_run(
    monkeypatch, _cognito_configured
):
    monkeypatch.setattr(settings, "api_key", "svc-key")

    for key in (None, "wrong-key"):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(
                sophia_routes.require_admin_or_internal(x_api_key=key, credentials=None)
            )
        assert exc.value.status_code in (401, 403)

    assert (
        asyncio.run(
            sophia_routes.require_admin_or_internal(
                x_api_key="svc-key", credentials=None
            )
        )
        is None
    )


def test_service_key_push_send_and_history_visibility_via_asyncio_run(
    monkeypatch, notification
):
    monkeypatch.setattr(settings, "api_key", "svc-key")
    sent_record = {**notification, "id": "ntf:svc", "title": "T", "body": "B"}
    body = CustomNotificationRequest(title="T", body="B", message_id="msg-history")
    with (
        patch.object(
            sophia_routes,
            "send_notification",
            AsyncMock(return_value={"sent": 1, "failed": 0, "results": []}),
        ) as send,
        patch.object(
            sophia_routes, "record_notification", AsyncMock(return_value=sent_record)
        ) as record,
        patch.object(
            sophia_routes, "list_notifications", AsyncMock(return_value=[sent_record])
        ) as listed,
    ):
        claims = asyncio.run(
            sophia_routes.require_admin_or_internal(
                x_api_key="svc-key", credentials=None
            )
        )
        response = asyncio.run(sophia_routes.push_send_custom(body, claims=claims))
        history = asyncio.run(sophia_routes.push_list_history())

    assert send.await_count == 1
    assert record.await_count == 1
    assert listed.await_count == 1
    assert response.notification.id == "ntf:svc"
    assert any(item.id == "ntf:svc" for item in history.items)
