import asyncio
import inspect
import logging
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

import main
import notifications
from config import settings

MESSAGE_BODY = {
    "name": "  Alice  ",
    "email": "Alice@Example.com ",
    "subject": "  Hello  ",
    "message": "  This is a test message  ",
}


def _message_warnings(caplog):
    return [
        record
        for record in caplog.records
        if record.name == "main" and record.levelno >= logging.WARNING
    ]


def test_post_messages_awaits_notify_hestia_after_clio_write_succeeds(
    client, mock_dynamo_svc, monkeypatch
):
    events = []
    dynamo_post, *_ = mock_dynamo_svc

    async def _write(*args, **kwargs):
        events.append("clio_write")
        return httpx.Response(200, json={"item": {}})

    async def _notify(message):
        events.append(("notify", message))
        return True

    dynamo_post.side_effect = _write
    monkeypatch.setattr(main, "_notify_hestia", AsyncMock(side_effect=_notify))

    response = client.post("/messages", json=MESSAGE_BODY)

    assert response.status_code == 201
    msg_id = response.json()["id"]
    assert events[0] == "clio_write"
    assert events[1][0] == "notify"
    notified = events[1][1]
    assert notified["id"] == msg_id
    assert notified["name"] == "Alice"
    assert notified["email"] == "alice@example.com"
    assert notified["subject"] == "Hello"
    assert notified["message"] == "This is a test message"
    assert notified["read"] is False
    main._notify_hestia.assert_awaited_once_with(notified)


def test_post_messages_does_not_notify_when_clio_write_fails(
    client, mock_dynamo_svc, monkeypatch
):
    dynamo_post, *_ = mock_dynamo_svc
    dynamo_post.side_effect = None
    dynamo_post.return_value = httpx.Response(500, text="boom")
    notify = AsyncMock(return_value=True)
    monkeypatch.setattr(main, "_notify_hestia", notify)

    response = client.post("/messages", json=MESSAGE_BODY)

    assert response.status_code == 502
    notify.assert_not_awaited()


def test_notify_hestia_exception_does_not_fail_message_creation(
    client, mock_dynamo_svc, monkeypatch, caplog
):
    dynamo_post, *_ = mock_dynamo_svc
    dynamo_post.side_effect = None
    dynamo_post.return_value = httpx.Response(200, json={"item": {}})
    notify = AsyncMock(side_effect=RuntimeError("push exploded"))
    monkeypatch.setattr(main, "_notify_hestia", notify)

    with caplog.at_level(logging.WARNING, logger="main"):
        response = client.post("/messages", json=MESSAGE_BODY)

    assert response.status_code == 201
    msg_id = response.json()["id"]
    assert isinstance(msg_id, str) and msg_id
    dynamo_post.assert_awaited_once()
    notify.assert_awaited_once()
    assert (
        "main",
        logging.WARNING,
        "contact notification failed: push exploded",
    ) in caplog.record_tuples


def test_notify_hestia_helper_builds_payload_and_delegates(monkeypatch):
    sender = AsyncMock(return_value=True)
    monkeypatch.setattr(main, "send_contact_notification", sender)

    result = asyncio.run(
        main._notify_hestia(
            {"id": "msg-1", "subject": "  Hello  ", "message": "body text"}
        )
    )

    assert result is True
    sender.assert_awaited_once_with(
        "New contact message", "Hello", "/messages/msg-1", message_id="msg-1"
    )


def test_notify_hestia_helper_falls_back_to_truncated_message_body(monkeypatch):
    sender = AsyncMock(return_value=True)
    monkeypatch.setattr(main, "send_contact_notification", sender)

    asyncio.run(
        main._notify_hestia({"id": "msg-2", "subject": "", "message": " m" * 600})
    )

    sender.assert_awaited_once_with(
        "New contact message", "m " * 500, "/messages/msg-2", message_id="msg-2"
    )


def test_notify_hestia_helper_swallows_exceptions_and_logs(monkeypatch, caplog):
    sender = AsyncMock(side_effect=RuntimeError("push exploded"))
    monkeypatch.setattr(main, "send_contact_notification", sender)

    with caplog.at_level(logging.WARNING, logger="main"):
        result = asyncio.run(main._notify_hestia({"id": "msg-3", "subject": "hi"}))

    assert result is False
    assert (
        "main",
        logging.WARNING,
        "contact notification failed: push exploded",
    ) in caplog.record_tuples


def test_get_and_put_message_handlers_do_not_call_notify_hestia():
    message_read_methods = {"GET", "PUT", "PATCH", "DELETE"}
    for route in main.app.routes:
        path = getattr(route, "path", "")
        methods = getattr(route, "methods", set()) or set()
        if path == "/messages" or path.startswith("/messages/"):
            assert not (
                methods & message_read_methods
            ), f"unexpected non-create /messages route {methods} {path}"

    for name, handler in inspect.getmembers(main, inspect.isfunction):
        if name in {"_notify_hestia", "submit_message"}:
            continue
        source = inspect.getsource(handler)
        assert "_notify_hestia" not in source, f"{name} must not call _notify_hestia"
    submit_source = inspect.getsource(main.submit_message)
    assert submit_source.count("_notify_hestia") == 1
    assert "await _notify_hestia(item)" in submit_source

    hestia_main = (
        Path(__file__).resolve().parents[2] / "hestia" / "src" / "main.py"
    ).read_text()
    assert "_notify_hestia" not in hestia_main


# COM-1685 push notification behavior tests
HESTIA_URL = "http://hestia.microservices.svc.cluster.local:8000"
HESTIA_KEY = "service-key-123"


@pytest.fixture(autouse=True)
def reset_notification_state(monkeypatch):
    monkeypatch.setattr(main, "_HESTIA_SUBSCRIBER_COUNT", None)
    notifications._reset_notification_dedupe()
    yield
    notifications._reset_notification_dedupe()


def configure(monkeypatch, url=HESTIA_URL, key=HESTIA_KEY):
    monkeypatch.setattr(settings, "hestia_svc_url", url)
    monkeypatch.setattr(settings, "hestia_api_key", key)


@pytest.fixture
def notification_client(monkeypatch):
    post = AsyncMock(
        return_value=httpx.Response(200, json={"sent": 1, "failed": 0, "results": []})
    )
    client_cls = MagicMock()
    client_cls.return_value.__aenter__.return_value.post = post
    monkeypatch.setattr(notifications, "httpx", MagicMock(AsyncClient=client_cls))
    return client_cls, post


@pytest.fixture
def message_body():
    return {
        "name": "Alice",
        "email": "alice@example.com",
        "subject": "Hello",
        "message": "Body",
    }


def test_post_message_triggers_hestia_push_with_expected_header_and_payload(
    client, mock_dynamo_svc, monkeypatch, notification_client, message_body
):
    configure(monkeypatch)
    _, post = notification_client

    response = client.post("/messages", json=message_body)

    assert response.status_code == 201
    message_id = response.json()["id"]
    post.assert_awaited_once()
    args, kwargs = post.await_args
    assert args == (f"{HESTIA_URL}/api/v1/push/send",)
    assert kwargs["json"] == {
        "title": "New contact message",
        "body": "Hello",
        "url": f"/messages/{message_id}",
        "message_id": message_id,
    }
    assert kwargs["headers"]["X-API-Key"] == HESTIA_KEY


def test_upstream_exception_still_creates_message(
    client, mock_dynamo_svc, monkeypatch, notification_client, message_body, caplog
):
    configure(monkeypatch)
    _, post = notification_client
    post.side_effect = httpx.ConnectError("push down")
    dynamo_post, *_ = mock_dynamo_svc

    with caplog.at_level(logging.WARNING, logger="notifications"):
        response = client.post("/messages", json=message_body)

    assert response.status_code == 201
    assert response.json()["id"]
    dynamo_post.assert_awaited_once()
    post.assert_awaited_once()
    assert (
        "notifications",
        logging.WARNING,
        "hestia push/send failed: push down",
    ) in caplog.record_tuples


def test_missing_config_makes_no_hestia_call(
    client, mock_dynamo_svc, monkeypatch, notification_client, message_body
):
    configure(monkeypatch, url="", key="")
    client_cls, post = notification_client

    response = client.post("/messages", json=message_body)

    assert response.status_code == 201
    client_cls.assert_not_called()
    post.assert_not_awaited()


@pytest.mark.parametrize("subscriber_info", [{"subscriber_count": 0}, {"subscribers": []}])
def test_zero_subscriber_count_skips_hestia_call(monkeypatch, subscriber_info):
    configure(monkeypatch)
    post = AsyncMock()
    client_cls = MagicMock()
    client_cls.return_value.__aenter__.return_value.post = post
    monkeypatch.setattr(main.httpx, "AsyncClient", client_cls)

    asyncio.run(main._notify_hestia({"id": "m1", "subject": "Hello", **subscriber_info}))

    client_cls.assert_not_called()
    post.assert_not_awaited()


def test_get_and_put_message_paths_do_not_trigger_push(
    client, monkeypatch, notification_client
):
    configure(monkeypatch)
    client_cls, post = notification_client

    assert client.get("/messages").status_code in (404, 405)
    assert client.put("/messages", json={"subject": "x"}).status_code in (404, 405)
    assert client.get("/messages/some-id").status_code in (404, 405)
    client_cls.assert_not_called()
    post.assert_not_awaited()
