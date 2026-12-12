"""Clio-backed persistence for alert routing configuration."""

import logging
from datetime import datetime, timezone

import httpx
from athena_client import UpstreamError
from config import settings

from shared.correlation import correlation_headers

logger = logging.getLogger(__name__)

APP_PARTITION = "alert-routing"
TIERS = ("critical", "warning", "info")
VALID_CHANNELS = ("webpush", "telegram", "email", "inapp")

DEFAULT_ROUTING = {
    "critical": {
        "tier": "critical",
        "channels": ["webpush", "telegram", "email"],
        "ack_minutes": 15,
        "escalate_to": "primary",
        "business_hours_only": False,
        "enabled": True,
    },
    "warning": {
        "tier": "warning",
        "channels": ["email", "inapp"],
        "ack_minutes": 480,
        "escalate_to": "primary",
        "business_hours_only": True,
        "enabled": True,
    },
    "info": {
        "tier": "info",
        "channels": ["inapp"],
        "ack_minutes": 0,
        "escalate_to": "none",
        "business_hours_only": False,
        "enabled": True,
    },
}


def _now() -> str:
    """Return the current UTC time as an ISO string."""
    return datetime.now(timezone.utc).isoformat()


def _normalize(tier: str, item: dict | None) -> dict:
    """Normalize stored routing data against the tier defaults."""
    config = dict(DEFAULT_ROUTING[tier])
    if item:
        for key in (
            "tier",
            "channels",
            "ack_minutes",
            "escalate_to",
            "business_hours_only",
            "enabled",
        ):
            if key in item:
                config[key] = item[key]

    config["tier"] = tier
    config["channels"] = [
        channel for channel in config.get("channels", []) if channel in VALID_CHANNELS
    ]
    try:
        config["ack_minutes"] = max(0, int(config["ack_minutes"]))
    except (TypeError, ValueError):
        config["ack_minutes"] = DEFAULT_ROUTING[tier]["ack_minutes"]
    config["business_hours_only"] = bool(config["business_hours_only"])
    config["enabled"] = bool(config["enabled"])
    return config


async def _get_item(tier: str) -> dict | None:
    """Fetch one routing configuration from Clio."""
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item/{APP_PARTITION}"
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.get(
            url,
            params={"id": tier},
            headers=correlation_headers(),
        )

    if response.status_code == 404:
        return None
    if response.status_code != 200:
        logger.error(
            "clio get alert routing returned %s: %s",
            response.status_code,
            response.text[:300],
        )
        raise UpstreamError(f"clio get alert routing returned {response.status_code}")
    return response.json().get("item")


async def _put_item(item: dict) -> dict:
    """Persist one routing configuration in Clio."""
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item"
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.post(
            url,
            json=item,
            headers=correlation_headers(),
        )

    if response.status_code != 200:
        logger.error(
            "clio put alert routing returned %s: %s",
            response.status_code,
            response.text[:300],
        )
        raise UpstreamError(f"clio put alert routing returned {response.status_code}")
    return response.json().get("item", item)


async def get_routing(tier: str) -> dict:
    """Return routing configuration for one severity tier."""
    if tier not in TIERS:
        raise ValueError(f"unknown alert routing tier: {tier}")
    return _normalize(tier, await _get_item(tier))


async def get_all_routing() -> list[dict]:
    """Return routing configuration for all severity tiers."""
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
        logger.error(
            "clio scan alert routing returned %s: %s",
            response.status_code,
            response.text[:300],
        )
        raise UpstreamError(f"clio scan alert routing returned {response.status_code}")

    stored = {
        item["id"]: item for item in response.json().get("items", []) if item.get("id")
    }
    return [_normalize(tier, stored.get(tier)) for tier in TIERS]


async def put_routing(tier: str, **fields) -> dict:
    """Upsert routing configuration for one severity tier."""
    if tier not in TIERS:
        raise ValueError(f"unknown alert routing tier: {tier}")

    item = await _get_item(tier) or {"app": APP_PARTITION, "id": tier}
    item.update(fields)
    item["app"] = APP_PARTITION
    item["id"] = tier
    item["updated_at"] = _now()

    normalized = _normalize(tier, item)
    item.update(normalized)
    stored = await _put_item(item)
    return _normalize(tier, stored)


async def update_routing(tier: str, data: dict) -> dict:
    """Update allowed routing fields for one severity tier."""
    allowed = {
        "channels",
        "ack_minutes",
        "escalate_to",
        "business_hours_only",
        "enabled",
    }
    return await put_routing(
        tier,
        **{key: value for key, value in data.items() if key in allowed},
    )
