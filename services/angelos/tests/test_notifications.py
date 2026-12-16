import asyncio
import logging
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from config import settings
from notifications import send_contact_notification

HESTIA_URL = "http://hestia.microservices.svc.cluster.local:8000"
HESTIA_KEY = "service-key-123"


@pytest.fixture
def configured_client(monkeypatch):
    monkeypatch.setattr(settings, "hestia_svc_url", f"{HESTIA_URL}/")
    monkeypatch.setattr(settings, "hestia_api_key", HESTIA_KEY)
    post = AsyncMock(return_value=MagicMock(status_code=200))
    with patch("notifications.httpx.AsyncClient") as client_cls:
        client_cls.return_value.__aenter__.return_value.post = post
        yield client_cls, post


@pytest.mark.parametrize(
    ("url", "key"),
    [("", ""), ("", HESTIA_KEY), (HESTIA_URL, "")],
    ids=["both-missing", "only-url-missing", "only-key-missing"],
)
def test_unconfigured_skips_silently(monkeypatch, caplog, url, key):
    monkeypatch.setattr(settings, "hestia_svc_url", url)
    monkeypatch.setattr(settings, "hestia_api_key", key)

    with caplog.at_level(logging.DEBUG, logger="notifications"):
        with patch("notifications.httpx.AsyncClient") as client_cls:
            result = asyncio.run(
                send_contact_notification(
                    "New contact message", "Hello", "/messages/abc"
                )
            )

    assert result is False
    client_cls.assert_not_called()
    assert not any(record.name == "notifications" for record in caplog.records)


def test_configured_posts_to_hestia_push_send(configured_client):
    client_cls, post = configured_client
    with patch(
        "notifications.correlation_headers",
        return_value={"X-Correlation-ID": "contact-123"},
    ):
        result = asyncio.run(
            send_contact_notification("New contact message", "Hello", "/messages/abc")
        )

    assert result is True
    client_cls.assert_called_once_with(timeout=3.0)
    post.assert_awaited_once_with(
        f"{HESTIA_URL}/api/v1/push/send",
        json={"title": "New contact message", "body": "Hello", "url": "/messages/abc"},
        headers={"X-Correlation-ID": "contact-123", "X-API-Key": HESTIA_KEY},
    )


@pytest.mark.parametrize(
    ("url", "extra_payload"), [(None, {}), ("", {"url": ""})], ids=["none", "empty"]
)
def test_configured_only_omits_url_when_none(configured_client, url, extra_payload):
    _, post = configured_client
    post.return_value.status_code = 204

    assert asyncio.run(send_contact_notification("New contact message", "Hello", url))
    assert post.call_args.kwargs["json"] == {
        "title": "New contact message",
        "body": "Hello",
        **extra_payload,
    }


def test_redirect_does_not_count_as_success(configured_client):
    _, post = configured_client
    post.return_value.status_code = 302

    assert (
        asyncio.run(send_contact_notification("New contact message", "Hello")) is False
    )


def test_http_error_returns_false_and_warns(configured_client, caplog):
    _, post = configured_client
    post.return_value.status_code = 500

    with caplog.at_level(logging.WARNING, logger="notifications"):
        result = asyncio.run(send_contact_notification("New contact message", "Hello"))

    assert result is False
    assert (
        "notifications",
        logging.WARNING,
        "hestia push/send returned 500; notification skipped",
    ) in caplog.record_tuples


def test_network_exception_returns_false_and_warns(configured_client, caplog):
    _, post = configured_client
    post.side_effect = httpx.ConnectError("boom")

    with caplog.at_level(logging.WARNING, logger="notifications"):
        result = asyncio.run(send_contact_notification("New contact message", "Hello"))

    assert result is False
    assert (
        "notifications",
        logging.WARNING,
        "hestia push/send failed: boom",
    ) in caplog.record_tuples
