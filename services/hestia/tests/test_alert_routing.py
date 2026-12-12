import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import alert_routing
import pytest


def _resp(status, json_data=None):
    r = MagicMock()
    r.status_code = status
    r.json = MagicMock(return_value=json_data or {})
    r.text = "err"
    return r


def _mock_client(mock_client):
    client = mock_client.return_value
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=None)
    return client


@patch("alert_routing.httpx.AsyncClient")
def test_get_routing_returns_defaults_on_404(mock_client):
    client = _mock_client(mock_client)
    client.get = AsyncMock(return_value=_resp(404))

    r = asyncio.run(alert_routing.get_routing("critical"))

    assert r["tier"] == "critical"
    assert r["channels"] == ["webpush", "telegram", "email"]
    assert r["ack_minutes"] == 15


@patch("alert_routing.httpx.AsyncClient")
def test_get_routing_uses_stored_item(mock_client):
    client = _mock_client(mock_client)
    client.get = AsyncMock(
        return_value=_resp(
            200,
            {
                "item": {
                    "app": "alert-routing",
                    "id": "warning",
                    "channels": ["email"],
                    "ack_minutes": 30,
                    "enabled": True,
                }
            },
        )
    )

    r = asyncio.run(alert_routing.get_routing("warning"))

    assert r["channels"] == ["email"]
    assert r["ack_minutes"] == 30


def test_get_routing_invalid_tier_raises():
    with pytest.raises(ValueError):
        asyncio.run(alert_routing.get_routing("nope"))


@patch("alert_routing.httpx.AsyncClient")
def test_get_routing_upstream_error(mock_client):
    client = _mock_client(mock_client)
    client.get = AsyncMock(return_value=_resp(500))

    with pytest.raises(Exception):
        asyncio.run(alert_routing.get_routing("critical"))


@patch("alert_routing.httpx.AsyncClient")
def test_get_all_routing_returns_all_tiers(mock_client):
    client = _mock_client(mock_client)
    client.post = AsyncMock(
        return_value=_resp(
            200,
            {"items": [{"id": "critical", "channels": ["telegram"]}]},
        )
    )

    res = asyncio.run(alert_routing.get_all_routing())

    assert len(res) == 3
    assert [tier["tier"] for tier in res] == ["critical", "warning", "info"]
    assert res[0]["channels"] == ["telegram"]
    assert res[1]["channels"] == alert_routing.DEFAULT_ROUTING["warning"]["channels"]
    assert res[2]["channels"] == alert_routing.DEFAULT_ROUTING["info"]["channels"]


@patch("alert_routing.httpx.AsyncClient")
def test_put_routing_persists_and_normalizes(mock_client):
    client = _mock_client(mock_client)
    client.get = AsyncMock(return_value=_resp(404))
    client.post = AsyncMock(
        return_value=_resp(
            200,
            {
                "item": {
                    "app": "alert-routing",
                    "id": "critical",
                    "channels": ["email"],
                    "ack_minutes": 20,
                    "escalate_to": "primary",
                    "business_hours_only": False,
                    "enabled": True,
                }
            },
        )
    )

    r = asyncio.run(
        alert_routing.put_routing(
            "critical",
            channels=["email"],
            ack_minutes=20,
        )
    )

    assert r["channels"] == ["email"]
    assert r["ack_minutes"] == 20
    client.post.assert_awaited()


def test_put_routing_invalid_tier_raises():
    with pytest.raises(ValueError):
        asyncio.run(alert_routing.put_routing("bogus", enabled=True))


def test_update_routing_filters_fields():
    with patch(
        "alert_routing.put_routing",
        new=AsyncMock(return_value={"tier": "info"}),
    ) as put_routing:
        r = asyncio.run(
            alert_routing.update_routing(
                "info",
                {"channels": ["inapp"], "junk": "x"},
            )
        )

    assert r == {"tier": "info"}
    put_routing.assert_awaited_once_with("info", channels=["inapp"])


def test_normalize_filters_invalid_channels_and_coerces():
    r = alert_routing._normalize(
        "info",
        {"channels": ["inapp", "bogus"], "ack_minutes": -5},
    )

    assert r["channels"] == ["inapp"]
    assert r["ack_minutes"] == 0
    assert r["enabled"] is True


def test_normalize_bad_ack_minutes_falls_back():
    r = alert_routing._normalize("critical", {"ack_minutes": "abc"})

    assert r["ack_minutes"] == 15
