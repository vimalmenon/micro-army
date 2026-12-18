import asyncio
import logging
from unittest.mock import AsyncMock, MagicMock

import httpx
import main
import notifications
import pytest

HESTIA_URL = "http://hestia.test:8000"
HESTIA_KEY = "svc-key"


@pytest.fixture
def hestia_client(monkeypatch):
    monkeypatch.setattr(notifications.settings, "hestia_svc_url", f"{HESTIA_URL}/")
    monkeypatch.setattr(notifications.settings, "hestia_api_key", HESTIA_KEY)
    get = AsyncMock()
    client_cls = MagicMock()
    client_cls.return_value.__aenter__.return_value.get = get
    monkeypatch.setattr(notifications.httpx, "AsyncClient", client_cls)
    return client_cls, get


@pytest.mark.parametrize(
    ("url", "key"),
    [("", ""), (HESTIA_URL, ""), ("", HESTIA_KEY)],
    ids=["both-missing", "only-url", "only-key"],
)
def test_helper_returns_zero_without_http_when_hestia_config_missing(
    monkeypatch, url, key
):
    monkeypatch.setattr(notifications.settings, "hestia_svc_url", url)
    monkeypatch.setattr(notifications.settings, "hestia_api_key", key)
    client_cls = MagicMock()
    monkeypatch.setattr(notifications.httpx, "AsyncClient", client_cls)

    assert asyncio.run(notifications.get_hestia_subscriber_count()) == 0
    client_cls.assert_not_called()


@pytest.mark.parametrize("wrapped", [True, False], ids=["items", "bare-list"])
def test_helper_returns_current_subscriber_count_from_hestia(
    monkeypatch, hestia_client, wrapped
):
    client_cls, get = hestia_client
    items = [{"id": "sub:1"}, {"id": "sub:2"}, {"id": "sub:3"}]
    get.return_value = httpx.Response(200, json={"items": items} if wrapped else items)
    monkeypatch.setattr(
        notifications, "correlation_headers", lambda: {"X-Correlation-ID": "corr-1"}
    )

    assert asyncio.run(notifications.get_hestia_subscriber_count()) == 3
    assert main.get_hestia_subscriber_count is notifications.get_hestia_subscriber_count
    client_cls.assert_called_once_with(timeout=3.0)
    get.assert_awaited_once_with(
        f"{HESTIA_URL}/api/v1/push/subscriptions",
        headers={"X-Correlation-ID": "corr-1", "X-API-Key": HESTIA_KEY},
    )


@pytest.mark.parametrize("status", [401, 403])
def test_helper_falls_back_to_clio_on_auth_error(
    monkeypatch, hestia_client, caplog, status
):
    client_cls, get = hestia_client
    get.return_value = httpx.Response(status)
    clio_post = AsyncMock(
        return_value=httpx.Response(
            200, json={"items": [{"id": "sub:1"}, {"id": "sub:2"}]}
        )
    )
    client_cls.return_value.__aenter__.return_value.post = clio_post
    monkeypatch.setattr(
        notifications, "correlation_headers", lambda: {"X-Correlation-ID": "corr-1"}
    )

    with caplog.at_level(logging.WARNING, logger="notifications"):
        assert asyncio.run(notifications.get_hestia_subscriber_count()) == 2

    assert (
        f"hestia push/subscriptions returned {status}; falling back to Clio lookup"
        in caplog.messages
    )
    clio_post.assert_awaited_once_with(
        f"{notifications.settings.dynamo_svc_url.rstrip('/')}/vimal/query",
        json={
            "key_condition_expression": "app = :app AND begins_with(id, :prefix)",
            "expression_attr_values": {":app": "push", ":prefix": "sub:"},
        },
        headers={"X-Correlation-ID": "corr-1"},
    )


@pytest.mark.parametrize(
    ("outcome", "warning"),
    [
        (
            httpx.ConnectError("clio down"),
            "clio subscriber count lookup failed: clio down",
        ),
        (httpx.Response(500), "clio push query returned 500; assuming 0 subscribers"),
        (
            httpx.Response(200, content=b"not JSON"),
            "clio subscriber count returned invalid JSON; assuming 0 subscribers",
        ),
        (
            httpx.Response(200, json={"items": "not-a-list"}),
            "clio subscriber count returned unexpected payload; assuming 0 subscribers",
        ),
    ],
    ids=["connect-error", "http-error", "invalid-json", "unexpected-payload"],
)
def test_helper_returns_zero_when_clio_fallback_fails(
    hestia_client, caplog, outcome, warning
):
    client_cls, get = hestia_client
    get.return_value = httpx.Response(401)
    clio_post = AsyncMock()
    client_cls.return_value.__aenter__.return_value.post = clio_post
    if isinstance(outcome, httpx.ConnectError):
        clio_post.side_effect = outcome
    else:
        clio_post.return_value = outcome

    with caplog.at_level(logging.WARNING, logger="notifications"):
        assert asyncio.run(notifications.get_hestia_subscriber_count()) == 0

    assert warning in caplog.messages


def test_helper_returns_zero_on_http_error_and_logs_warning(hestia_client, caplog):
    client_cls, get = hestia_client
    get.return_value = httpx.Response(503)

    with caplog.at_level(logging.WARNING, logger="notifications"):
        assert asyncio.run(notifications.get_hestia_subscriber_count()) == 0

    assert "hestia push/subscriptions returned 503; assuming 0 subscribers" in (
        caplog.messages
    )
    client_cls.assert_called_once_with(timeout=3.0)


def test_helper_returns_zero_on_exception_and_logs_warning(hestia_client, caplog):
    _, get = hestia_client
    get.side_effect = httpx.ConnectError("down")

    with caplog.at_level(logging.WARNING, logger="notifications"):
        assert asyncio.run(notifications.get_hestia_subscriber_count()) == 0

    assert "hestia subscriber count lookup failed: down" in caplog.messages


@pytest.mark.parametrize(
    ("content", "problem"),
    [(b"not JSON", "invalid JSON"), (b'{"items":"not-a-list"}', "unexpected payload")],
)
def test_helper_returns_zero_on_invalid_json_or_unexpected_payload(
    hestia_client, caplog, content, problem
):
    _, get = hestia_client
    get.return_value = httpx.Response(200, content=content)

    with caplog.at_level(logging.WARNING, logger="notifications"):
        assert asyncio.run(notifications.get_hestia_subscriber_count()) == 0

    assert (
        f"hestia subscriber count returned {problem}; assuming 0 subscribers"
        in caplog.messages
    )
