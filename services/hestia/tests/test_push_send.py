import asyncio
import logging
from unittest.mock import AsyncMock, patch

import pytest

import sophia_routes
from config import settings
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
