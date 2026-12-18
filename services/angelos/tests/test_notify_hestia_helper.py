import asyncio
import logging
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import main
import pytest
from config import settings

HESTIA_URL = "http://hestia.microservices.svc.cluster.local:8000"
HESTIA_KEY = "service-key-123"


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setattr(settings, "hestia_svc_url", f"{HESTIA_URL}/")
    monkeypatch.setattr(settings, "hestia_api_key", HESTIA_KEY)
    monkeypatch.setattr(main, "_HESTIA_SUBSCRIBER_COUNT", None)
    post = AsyncMock(return_value=MagicMock(status_code=200))
    with patch("main.httpx.AsyncClient") as client_cls:
        client_cls.return_value.__aenter__.return_value.post = post
        yield client_cls, post


def test_notify_hestia_returns_early_when_config_missing(monkeypatch):
    monkeypatch.setattr(settings, "hestia_svc_url", "")
    monkeypatch.setattr(settings, "hestia_api_key", "")
    with patch("main.httpx.AsyncClient") as client_cls:
        asyncio.run(
            main._notify_hestia({"id": "m1", "subject": "Hello", "message": "Body"})
        )
    client_cls.assert_not_called()


@pytest.mark.parametrize(
    "message",
    [
        {"id": "m1", "subject": "Hello", "subscriber_count": 0},
        {"id": "m2", "subject": "Hello", "subscribers": []},
    ],
)
def test_notify_hestia_returns_early_when_zero_subscribers(configured, message):
    client_cls, post = configured
    asyncio.run(main._notify_hestia(message))
    client_cls.assert_not_called()
    post.assert_not_awaited()


def test_notify_hestia_sends_subject_when_present(monkeypatch):
    sender = AsyncMock(return_value=True)
    monkeypatch.setattr(main, "send_contact_notification", sender)
    asyncio.run(
        main._notify_hestia(
            {"id": "msg-42", "subject": "Project inquiry", "message": "Long body"}
        )
    )

    sender.assert_awaited_once_with(
        "New contact message", "Project inquiry", "/messages/msg-42", message_id="msg-42"
    )


def test_notify_hestia_preserves_message_when_subject_missing(monkeypatch):
    sender = AsyncMock(return_value=True)
    monkeypatch.setattr(main, "send_contact_notification", sender)
    long_message = "x" * 500
    asyncio.run(
        main._notify_hestia({"id": "msg-7", "subject": "  ", "message": long_message})
    )

    sender.assert_awaited_once_with(
        "New contact message", long_message, "/messages/msg-7", message_id="msg-7"
    )


def test_notify_hestia_catches_exceptions_and_warns(configured, caplog):
    _, post = configured
    post.side_effect = httpx.ReadTimeout("timed out")

    with caplog.at_level(logging.WARNING, logger="main"):
        asyncio.run(main._notify_hestia({"id": "msg-9", "subject": "Hello"}))

    assert any("timed out" in record.getMessage() for record in caplog.records)
