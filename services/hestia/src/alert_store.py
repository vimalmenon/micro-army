"""Clio-backed persistence for alert acknowledgement, mute, and snooze state."""

import logging
from datetime import datetime, timezone

import httpx
from shared.correlation import correlation_headers

from athena_client import UpstreamError
from config import settings

logger = logging.getLogger(__name__)

APP_PARTITION = "alerts"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _state(item: dict | None) -> dict:
    item = item or {}
    return {
        "acknowledged": bool(item.get("acknowledged", False)),
        "muted_until": item.get("muted_until"),
        "snoozed_until": item.get("snoozed_until"),
    }


async def _get_item(alert_id: str) -> dict | None:
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item/{APP_PARTITION}"
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.get(
            url,
            params={"id": alert_id},
            headers=correlation_headers(),
        )

    if response.status_code == 404:
        return None
    if response.status_code != 200:
        logger.error("clio get alert state returned %s: %s", response.status_code, response.text[:300])
        raise UpstreamError(f"clio get alert state returned {response.status_code}")
    return response.json().get("item")


async def _put(item: dict) -> dict:
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item"
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.post(url, json=item, headers=correlation_headers())

    if response.status_code != 200:
        logger.error("clio put alert state returned %s: %s", response.status_code, response.text[:300])
        raise UpstreamError(f"clio put alert state returned {response.status_code}")
    return response.json().get("item", item)


async def get_state(alert_id: str) -> dict:
    """Return persisted state for an alert, or default state when absent."""
    return _state(await _get_item(alert_id))


async def set_state(alert_id: str, **fields) -> dict:
    """Persist one or more state fields for an alert."""
    item = await _get_item(alert_id) or {"app": APP_PARTITION, "id": alert_id}
    item.update(fields)
    item["app"] = APP_PARTITION
    item["id"] = alert_id
    item["updated_at"] = _now()

    stored = await _put(item)
    return _state(stored)


async def list_states() -> dict[str, dict]:
    """Return persisted alert states keyed by alert ID."""
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/scan"
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.post(
            url,
            json={
                "filter_expression": "#app = :app_val",
                "expression_attr_values": {":app_val": APP_PARTITION},
                "expression_attr_names": {"#app": "app"},
                "limit": 200,
            },
            headers=correlation_headers(),
        )

    if response.status_code != 200:
        logger.error("clio scan alert states returned %s: %s", response.status_code, response.text[:300])
        raise UpstreamError(f"clio scan alert states returned {response.status_code}")

    return {
        item["id"]: _state(item)
        for item in response.json().get("items", [])
        if item.get("id")
    }
