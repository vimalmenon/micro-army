"""Clio-backed persistence for integration configuration records."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from clio_client import get_item_strict as get_item
from clio_client import put_item

logger = logging.getLogger(__name__)
APP_PARTITION = "integration-config"


def _now() -> str:
    """Return the current UTC time as an ISO-8601 string."""
    return datetime.now(timezone.utc).isoformat()


async def read_config(config_id: str) -> dict[str, Any] | None:
    """Read an integration config record from Clio KV; returns None when absent or on Clio failure (fail-soft)."""
    try:
        item = await get_item(APP_PARTITION, config_id)
        return item if isinstance(item, dict) else None
    except Exception as exc:
        logger.error("Failed to read integration config %s: %s", config_id, exc)
        return None


async def upsert_config(
    config_id: str,
    *,
    name: str | None = None,
    enabled: bool | None = None,
    config: dict[str, Any] | None = None,
    actor: str = "admin",
    updated_by: str | None = None,
    **extra: Any,
) -> dict[str, Any] | None:
    """Create or update an integration config in Clio KV, preserving created_at and refreshing updated_at/updated_by; returns persisted record or None on Clio failure (fail-soft)."""
    if not isinstance(config_id, str) or not config_id.strip():
        raise ValueError("config_id is required")
    config_id = config_id.strip()
    if config is not None and not isinstance(config, dict):
        raise ValueError("config must be a dict")

    try:
        existing = await get_item(APP_PARTITION, config_id)
    except Exception as exc:
        logger.error("Failed to read integration config %s before upsert: %s", config_id, exc)
        return None

    existing = existing if isinstance(existing, dict) else {}
    now = _now()
    created_at = existing.get("created_at") or now
    updater = updated_by if isinstance(updated_by, str) and updated_by.strip() else actor
    fields: dict[str, Any] = {**existing, **extra}
    fields.pop("app", None)
    fields.pop("id", None)
    if name is not None:
        fields["name"] = name
    else:
        fields.setdefault("name", config_id)
    if enabled is not None:
        fields["enabled"] = bool(enabled)
    else:
        fields.setdefault("enabled", True)
    if config is not None:
        fields["config"] = config
    else:
        fields.setdefault("config", {})
    fields.update(created_at=created_at, updated_at=now, updated_by=updater, actor=updater)

    try:
        saved = await put_item(APP_PARTITION, config_id, **fields)
    except Exception as exc:
        logger.error("Failed to upsert integration config %s: %s", config_id, exc)
        return None

    logger.info("Upserted integration config %s by %s", config_id, updater)
    result = saved if isinstance(saved, dict) else fields
    result.setdefault("app", APP_PARTITION)
    result.setdefault("id", config_id)
    result["created_at"] = result.get("created_at") or created_at
    result["updated_at"] = result.get("updated_at") or now
    result["updated_by"] = result.get("updated_by") or updater
    return result


read_integration_config = read_config
get_config = read_config
read_integration_config_record = read_config
upsert_integration_config = upsert_config
save_config = upsert_config
