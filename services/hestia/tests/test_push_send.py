import asyncio
import inspect
import logging
from unittest.mock import AsyncMock, patch

import pytest
import sophia_routes
from athena_client import UpstreamError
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


def test_send_push_notification_helper_is_annotated_documented_and_logs_success(caplog):
    helper = sophia_routes.send_push_notification
    assert inspect.iscoroutinefunction(helper)
    assert helper.__doc__
    assert inspect.signature(helper).return_annotation is not inspect.Signature.empty
    upstream_result = {"sent": 2, "failed": 1, "results": [{"status": "sent"}]}
    with (
        patch.object(
            sophia_routes, "send_notification", AsyncMock(return_value=upstream_result)
        ) as send,
        caplog.at_level(logging.INFO, logger=sophia_routes.__name__),
    ):
        result = asyncio.run(helper("T", "B", "https://example.test"))

    assert result == upstream_result
    send.assert_awaited_once_with("T", "B", "https://example.test")
    assert "custom push notification sent: title=T sent=2 failed=1" in caplog.messages


def test_send_push_notification_helper_logs_error_and_raises_502_upstream_failure(
    caplog,
):
    helper = sophia_routes.send_push_notification
    with (
        patch.object(
            sophia_routes,
            "send_notification",
            AsyncMock(side_effect=UpstreamError("push exploded")),
        ),
        caplog.at_level(logging.ERROR, logger=sophia_routes.__name__),
        pytest.raises(HTTPException) as exc,
    ):
        asyncio.run(helper("T", "B", None))

    assert exc.value.status_code == 502
    assert "push exploded" in exc.value.detail
    assert (
        "upstream error sending custom notification: push exploded" in caplog.messages
    )


def test_push_send_custom_delegates_to_module_helper_with_payload_fields(notification):
    assert inspect.iscoroutinefunction(sophia_routes.push_send_custom)
    body = CustomNotificationRequest(
        title="Delegated",
        body="Body",
        url="https://example.test/u",
        message_id="msg-helper",
    )
    with (
        patch.object(
            sophia_routes,
            "send_push_notification",
            AsyncMock(return_value={"sent": 1, "failed": 0, "results": []}),
        ) as helper,
        patch.object(
            sophia_routes, "record_notification", AsyncMock(return_value=notification)
        ) as record,
    ):
        response = asyncio.run(sophia_routes.push_send_custom(body, claims=None))

    helper.assert_awaited_once_with("Delegated", "Body", "https://example.test/u")
    record.assert_awaited_once_with("Delegated", "Body", "angelos")
    assert response.notification.id == "ntf:svc"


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

    assert first.deduped is False
    assert first.skipped is False
    assert second.deduped is True
    assert second.skipped is True
    assert second.notification.id == first.notification.id == "ntf:svc"
    send.assert_awaited_once()
    record.assert_awaited_once()
    assert "duplicate push message_id skipped: msg-dup" in caplog.messages


def test_retried_post_same_message_id_returns_200_deduped_response(
    client, monkeypatch, _cognito_configured, notification
):
    monkeypatch.setattr(settings, "api_key", "svc-key")
    sophia_routes._PUSH_MESSAGE_CACHE.clear()
    headers = {"X-API-Key": "svc-key"}
    payload = {"title": "T", "body": "B", "message_id": "msg-retry"}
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
        first = client.post("/push/send", headers=headers, json=payload)
        second = client.post("/push/send", headers=headers, json=payload)

    assert first.status_code == second.status_code == 200
    first_json = first.json()
    second_json = second.json()
    assert first_json["deduped"] is False
    assert first_json["skipped"] is False
    assert second_json["deduped"] is True
    assert second_json["skipped"] is True
    assert first_json["notification"]["id"] == "ntf:svc"
    assert second_json["notification"]["id"] == "ntf:svc"
    send.assert_awaited_once()
    record.assert_awaited_once()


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
