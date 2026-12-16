import logging
from unittest.mock import AsyncMock, MagicMock

import httpx
import main
import notifications
import pytest
from config import settings

HESTIA_URL = "http://hestia.microservices.svc.cluster.local:8000"
HESTIA_KEY = "service-key-123"


@pytest.fixture(autouse=True)
def reset_notification_dedupe():
    notifications._reset_notification_dedupe()
    yield
    notifications._reset_notification_dedupe()


def _configure(monkeypatch, url=HESTIA_URL, key=HESTIA_KEY):
    monkeypatch.setattr(settings, "hestia_svc_url", url)
    monkeypatch.setattr(settings, "hestia_api_key", key)


def _mock_notification_client(post):
    client_cls = MagicMock()
    client_cls.return_value.__aenter__.return_value.post = post
    return client_cls


@pytest.fixture
def notification_client(monkeypatch):
    post = AsyncMock(
        return_value=httpx.Response(200, json={"sent": 1, "failed": 0, "results": []})
    )
    client_cls = _mock_notification_client(post)
    # Patch the module binding, not the shared httpx.AsyncClient attribute.
    monkeypatch.setattr(notifications, "httpx", MagicMock(AsyncClient=client_cls))
    return client_cls, post


@pytest.fixture
def message_body():
    return {
        "name": "Alice",
        "email": "alice@example.com",
        "subject": "Hello",
        "message": "This is a test message",
    }


def _notification_warnings(caplog):
    return [
        record.message
        for record in caplog.records
        if record.name == "notifications" and record.levelno >= logging.WARNING
    ]


def test_success_triggers_exactly_one_push_with_title_body_url(
    client, mock_dynamo_svc, monkeypatch, notification_client, message_body
):
    _configure(monkeypatch)
    _, notify_post = notification_client
    dynamo_post, *_ = mock_dynamo_svc

    response = client.post("/messages", json=message_body)

    assert response.status_code == 201
    msg_id = response.json()["id"]
    notify_post.assert_awaited_once()
    assert notify_post.call_args.args == (f"{HESTIA_URL}/api/v1/push/send",)
    assert notify_post.call_args.kwargs["json"] == {
        "title": "New contact message",
        "body": "Hello",
        "url": f"/messages/{msg_id}",
        "message_id": msg_id,
    }
    assert notify_post.call_args.kwargs["headers"]["X-API-Key"] == HESTIA_KEY
    dynamo_post.assert_awaited_once()


def test_empty_subject_uses_message_body_truncated(
    client, mock_dynamo_svc, monkeypatch, notification_client, message_body
):
    _configure(monkeypatch)
    _, notify_post = notification_client

    response = client.post(
        "/messages",
        json={**message_body, "subject": "   ", "message": f" {'m' * 1200} "},
    )

    assert response.status_code == 201
    notify_post.assert_awaited_once()
    payload = notify_post.call_args.kwargs["json"]
    assert payload["body"] == "m" * 1000
    assert payload["url"] == f"/messages/{response.json()['id']}"


def test_hestia_http_failure_still_stores_message_and_warns(
    client, mock_dynamo_svc, monkeypatch, notification_client, message_body, caplog
):
    _configure(monkeypatch)
    _, notify_post = notification_client
    notify_post.return_value = httpx.Response(500)
    dynamo_post, *_ = mock_dynamo_svc

    with caplog.at_level(logging.WARNING):
        response = client.post("/messages", json=message_body)

    assert response.status_code == 201
    dynamo_post.assert_awaited_once()
    assert _notification_warnings(caplog) == [
        "hestia push/send returned 500; notification skipped"
    ]


def test_hestia_timeout_still_stores_message_and_warns(
    client, mock_dynamo_svc, monkeypatch, notification_client, message_body, caplog
):
    _configure(monkeypatch)
    _, notify_post = notification_client
    notify_post.side_effect = httpx.ReadTimeout("timed out")
    dynamo_post, *_ = mock_dynamo_svc

    with caplog.at_level(logging.WARNING):
        response = client.post("/messages", json=message_body)

    assert response.status_code == 201
    dynamo_post.assert_awaited_once()
    assert _notification_warnings(caplog) == ["hestia push/send failed: timed out"]


def test_unexpected_notification_exception_is_fail_soft(
    client, mock_dynamo_svc, monkeypatch, message_body, caplog
):
    _configure(monkeypatch)
    notify = AsyncMock(side_effect=RuntimeError("boom"))
    monkeypatch.setattr(main, "send_contact_notification", notify)
    dynamo_post, *_ = mock_dynamo_svc

    with caplog.at_level(logging.WARNING):
        response = client.post("/messages", json=message_body)

    assert response.status_code == 201
    dynamo_post.assert_awaited_once()
    notify.assert_awaited_once()
    assert (
        "main",
        logging.WARNING,
        "contact notification failed: boom",
    ) in caplog.record_tuples


def test_missing_config_skips_notification_silently(
    client, mock_dynamo_svc, monkeypatch, notification_client, message_body, caplog
):
    _configure(monkeypatch, url="", key="")
    client_cls, _ = notification_client
    dynamo_post, *_ = mock_dynamo_svc

    response = client.post("/messages", json=message_body)

    assert response.status_code == 201
    dynamo_post.assert_awaited_once()
    client_cls.assert_not_called()
    assert not _notification_warnings(caplog)


def test_zero_subscribers_skips_notification_without_warning(
    client, mock_dynamo_svc, monkeypatch, notification_client, message_body, caplog
):
    _configure(monkeypatch)
    client_cls, notify_post = notification_client
    notify_post.return_value = httpx.Response(
        200, json={"sent": 0, "failed": 0, "results": []}
    )
    dynamo_post, *_ = mock_dynamo_svc

    response = client.post("/messages", json=message_body)

    assert response.status_code == 201
    dynamo_post.assert_awaited_once()
    client_cls.assert_called_once()
    notify_post.assert_awaited_once()
    assert not _notification_warnings(caplog)


def test_listing_or_reading_messages_does_not_notify(
    client, monkeypatch, notification_client
):
    _configure(monkeypatch)
    client_cls, _ = notification_client

    assert client.get("/messages").status_code in (404, 405)
    assert client.get("/messages/some-id").status_code in (404, 405)
    assert client.get("/health").status_code == 200
    assert not any(
        "GET" in (route.methods or set())
        and (route.path == "/messages" or route.path.startswith("/messages/"))
        for route in main.app.routes
    )
    client_cls.assert_not_called()


def test_duplicate_message_id_does_not_double_notify(
    client, mock_dynamo_svc, monkeypatch, notification_client, message_body, caplog
):
    _configure(monkeypatch)
    msg_id = "11111111-1111-4111-8111-111111111111"
    monkeypatch.setattr(main, "uuid", MagicMock(uuid4=MagicMock(return_value=msg_id)))
    _, notify_post = notification_client
    dynamo_post, *_ = mock_dynamo_svc

    for _ in range(2):
        response = client.post("/messages", json=message_body)
        assert response.status_code == 201
        assert response.json()["id"] == msg_id

    assert dynamo_post.await_count == 2
    notify_post.assert_awaited_once()
    assert not _notification_warnings(caplog)


def test_dynamo_failure_does_not_notify(
    client, mock_dynamo_svc, monkeypatch, notification_client, message_body
):
    _configure(monkeypatch)
    client_cls, _ = notification_client
    dynamo_post, *_ = mock_dynamo_svc
    dynamo_post.return_value.status_code = 500

    response = client.post("/messages", json=message_body)

    assert response.status_code == 502
    dynamo_post.assert_awaited_once()
    client_cls.assert_not_called()
