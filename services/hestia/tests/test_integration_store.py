import asyncio
from datetime import datetime, timedelta
from unittest.mock import patch

import integration_store as store
import pytest
from athena_client import UpstreamError
from httpx import ConnectError


def test_list_integrations_returns_defaults_with_stored_overrides():
    stored = [
        {"id": "z-extra"},
        {"name": "Missing ID"},
        {
            "id": "telegram",
            "app": "integrations",
            "name": "Telegram Prod",
            "enabled": True,
            "updated_by": "ops",
        },
        {
            "id": "custom",
            "app": "integrations",
            "name": "Custom Hook",
            "type": "webhook",
            "enabled": True,
            "config": {"url": "https://example.com"},
        },
    ]
    with patch.object(store, "query_items", return_value=stored) as query:
        result = asyncio.run(store.list_integrations())

    query.assert_awaited_once_with("integrations")
    assert [item["id"] for item in result] == [
        "webpush",
        "telegram",
        "email",
        "custom",
        "z-extra",
    ]
    webpush, telegram, email, custom, _ = result
    assert webpush["enabled"] is True
    assert email["enabled"] is False
    assert telegram["name"] == "Telegram Prod"
    assert telegram["enabled"] is True
    assert telegram["type"] == "telegram"
    assert telegram["updated_by"] == "ops"
    assert custom["config"] == {"url": "https://example.com"}
    assert custom["created_at"] is None
    assert "app" not in custom


def test_list_integrations_is_fail_soft_on_query_error():
    with patch.object(store, "query_items", side_effect=RuntimeError("clio down")):
        result = asyncio.run(store.list_integrations())

    assert [item["id"] for item in result] == ["webpush", "telegram", "email"]


def test_read_integration_returns_stored_then_default_then_none():
    with patch.object(
        store,
        "get_item",
        side_effect=[
            {"id": "custom", "name": "Custom Hook", "config": []},
            None,
            None,
        ],
    ):
        custom = asyncio.run(store.read_integration("custom"))
        webpush = asyncio.run(store.get_integration("webpush"))
        missing = asyncio.run(store.read_integration("missing"))

    assert custom["name"] == "Custom Hook"
    assert custom["config"] == {}
    assert webpush["name"] == "Web Push"
    assert webpush["enabled"] is True
    assert missing is None


def test_read_integration_defaults_are_independent_when_clio_fails():
    with patch.object(store, "get_item", side_effect=UpstreamError("clio down")):
        first = asyncio.run(store.read_integration("webpush"))
        first["config"]["key"] = "value"
        second = asyncio.run(store.read_integration("webpush"))

    assert second["config"] == {}


def test_upsert_integration_persists_actor_audit_fields():
    config = {"url": "https://example.com"}
    with (
        patch.object(store, "get_item", return_value=None),
        patch.object(store, "put_item", return_value={"id": "custom"}) as put,
    ):
        result = asyncio.run(
            store.upsert_integration(
                " custom ",
                name="Custom Hook",
                enabled=True,
                config=config,
                actor="alice",
            )
        )

    assert result["id"] == "custom"
    assert result["name"] == "Custom Hook"
    assert result["type"] == "webhook"
    assert result["enabled"] is True
    assert result["config"] == config
    assert result["updated_by"] == "alice"
    assert result["created_at"] == result["updated_at"]
    assert datetime.fromisoformat(result["updated_at"]).utcoffset() == timedelta(0)
    put.assert_awaited_once_with(
        "integrations",
        "custom",
        **{key: value for key, value in result.items() if key != "id"},
    )


@pytest.mark.parametrize(
    ("integration_id", "kwargs", "message"),
    [(" ", {}, "integration_id"), ("custom", {"config": []}, "config")],
)
def test_upsert_integration_rejects_invalid_input(integration_id, kwargs, message):
    with pytest.raises(ValueError, match=message):
        asyncio.run(store.upsert_integration(integration_id, **kwargs))


def test_upsert_integration_maps_transport_failure():
    with (
        patch.object(store, "get_item", return_value=None),
        patch.object(store, "put_item", side_effect=ConnectError("connection refused")),
        pytest.raises(UpstreamError, match="Clio integration write failed"),
    ):
        asyncio.run(store.upsert_integration("webpush", enabled=False))


@pytest.mark.parametrize(
    ("stored", "expected_name"),
    [
        (None, "Web Push"),
        (
            {
                "id": "webpush",
                "name": "Production Push",
                "config": {"topics": ["ops"]},
                "created_at": "2026-12-16T00:00:00+00:00",
            },
            "Production Push",
        ),
    ],
)
def test_set_integration_enabled_preserves_fields_and_updates_audit(
    stored, expected_name
):
    with (
        patch.object(store, "get_item", return_value=stored),
        patch.object(store, "put_item", return_value=None) as put,
    ):
        result = asyncio.run(
            store.set_integration_enabled("webpush", False, actor="bob")
        )

    assert result["id"] == "webpush"
    assert result["name"] == expected_name
    assert result["type"] == "webpush"
    assert result["enabled"] is False
    assert result["updated_by"] == "bob"
    if stored:
        assert result["created_at"] == stored["created_at"]
        assert result["config"] == stored["config"]
    put.assert_awaited_once_with(
        "integrations",
        "webpush",
        **{key: value for key, value in result.items() if key != "id"},
    )


def test_set_integration_enabled_unknown_raises():
    with (
        patch.object(store, "get_item", return_value=None),
        patch.object(store, "put_item") as put,
        pytest.raises(ValueError, match="unknown integration"),
    ):
        asyncio.run(store.set_integration_enabled("nope", True))
    put.assert_not_awaited()


def test_test_integration_webpush_uses_push_test_notification():
    details = {"sent": 2, "failed": 0, "results": [{"endpoint": "x", "ok": True}]}
    with (
        patch.object(store, "get_item", return_value=None),
        patch.object(
            store, "send_test_notification", return_value=details
        ) as send_test,
        patch.object(store, "send_notification") as send,
    ):
        result = asyncio.run(store.test_integration("webpush"))

    assert result["success"] is True
    assert result["integration_id"] == "webpush"
    assert "2 sent" in result["message"]
    assert result["details"] == details
    assert datetime.fromisoformat(result["tested_at"]).utcoffset() == timedelta(0)
    send_test.assert_awaited_once_with()
    send.assert_not_awaited()


def test_test_integration_other_channel_uses_send_notification():
    with (
        patch.object(store, "get_item", return_value=None),
        patch.object(store, "send_notification", return_value={"sent": 1}) as send,
        patch.object(store, "send_test_notification") as send_test,
    ):
        result = asyncio.run(store.test_integration("telegram"))

    assert result["success"] is True
    send.assert_awaited_once_with(
        "Integration test: Telegram",
        "Test notification from Hestia integration settings",
        None,
    )
    send_test.assert_not_awaited()


@pytest.mark.parametrize(
    ("details", "message"),
    [
        ({"sent": 0, "failed": 1, "results": []}, "0 sent, 1 failed"),
        ({"error": "notification error"}, "notification error"),
    ],
)
def test_test_integration_reports_failed_delivery(details, message):
    with (
        patch.object(store, "get_item", return_value=None),
        patch.object(store, "send_test_notification", return_value=details),
    ):
        result = asyncio.run(store.test_integration("webpush"))

    assert result["success"] is False
    assert message in result["message"]


def test_test_integration_catches_push_exception_fail_soft():
    with (
        patch.object(store, "get_item", return_value=None),
        patch.object(
            store, "send_test_notification", side_effect=RuntimeError("push down")
        ),
    ):
        result = asyncio.run(store.test_integration("webpush"))

    assert result["success"] is False
    assert "push down" in result["message"]
    assert result["details"] == {"error": "push down"}


def test_test_integration_unknown_raises():
    with (
        patch.object(store, "get_item", return_value=None),
        pytest.raises(ValueError, match="unknown integration"),
    ):
        asyncio.run(store.test_integration("nope"))
