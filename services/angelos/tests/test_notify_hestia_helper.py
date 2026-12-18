import asyncio
import logging
from unittest.mock import AsyncMock

import httpx
import pytest

import main
from config import settings

HESTIA_URL = "http://hestia.microservices.svc.cluster.local:8000"
HESTIA_KEY = "service-key-123"


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setattr(settings, "hestia_svc_url", HESTIA_URL)
    monkeypatch.setattr(settings, "hestia_api_key", HESTIA_KEY)
    monkeypatch.setattr(main, "_HESTIA_SUBSCRIBER_COUNT", None)
    sender = AsyncMock(return_value=True)
    monkeypatch.setattr(main, "send_contact_notification", sender)
    return sender


def test_notify_hestia_returns_false_when_config_missing(monkeypatch):
    monkeypatch.setattr(settings, "hestia_svc_url", "")
    monkeypatch.setattr(settings, "hestia_api_key", "")
    sender = AsyncMock(return_value=True)
    monkeypatch.setattr(main, "send_contact_notification", sender)

    result = asyncio.run(
        main._notify_hestia({"id": "m1", "subject": "Hello", "message": "Body"})
    )

    assert result is False
    sender.assert_not_awaited()


@pytest.mark.parametrize(
    "message",
    [
        {"id": "m1", "subject": "Hello", "subscriber_count": 0},
        {"id": "m2", "subject": "Hello", "subscribers_count": 0},
        {"id": "m3", "subject": "Hello", "subscribers": []},
    ],
)
def test_notify_hestia_returns_false_when_zero_subscribers(configured, message):
    result = asyncio.run(main._notify_hestia(message))

    assert result is False
    configured.assert_not_awaited()


def test_notify_hestia_returns_false_when_subscriber_override_zero(
    configured, monkeypatch
):
    monkeypatch.setattr(main, "_HESTIA_SUBSCRIBER_COUNT", 0)

    result = asyncio.run(main._notify_hestia({"id": "m4", "subject": "Hello"}))

    assert result is False
    configured.assert_not_awaited()


def test_notify_hestia_delegates_subject_payload_with_message_id(configured):
    result = asyncio.run(
        main._notify_hestia(
            {"id": "msg-42", "subject": "Project inquiry", "message": "Long body"}
        )
    )

    assert result is True
    configured.assert_awaited_once_with(
        "New contact message",
        "Project inquiry",
        "/messages/msg-42",
        message_id="msg-42",
    )


def test_notify_hestia_uses_truncated_message_when_subject_missing(configured):
    long_message = "x" * 500

    asyncio.run(
        main._notify_hestia({"id": "msg-7", "subject": "  ", "message": long_message})
    )

    configured.assert_awaited_once_with(
        "New contact message",
        long_message[:1000],
        "/messages/msg-7",
        message_id="msg-7",
    )


def test_notify_hestia_catches_exceptions_and_warns(configured, caplog):
    configured.side_effect = httpx.ReadTimeout("timed out")

    with caplog.at_level(logging.WARNING, logger="main"):
        result = asyncio.run(main._notify_hestia({"id": "msg-9", "subject": "Hello"}))

    assert result is False
    assert any("timed out" in record.getMessage() for record in caplog.records)
