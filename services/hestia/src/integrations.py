"""Clio KV persistence helpers for integration enable/disable state."""

import logging
from datetime import datetime, timezone
from typing import Any

from clio_client import get_item, put_item

logger = logging.getLogger(__name__)

APP_PARTITION = "integrations"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


async def get_integration_state(integration_id: str) -> dict[str, Any] | None:
    """Read integration state from Clio KV, failing soft on upstream errors."""
    try:
        item = await get_item(APP_PARTITION, integration_id)
    except Exception as exc:  # noqa: BLE001 — fail soft on Clio errors
        logger.error("failed to read integration state %s: %s", integration_id, exc)
        return None
    if not isinstance(item, dict):
        return None
    return {
        **item,
        "id": integration_id,
        "enabled": bool(item.get("enabled", True)),
    }


async def set_integration_state(
    integration_id: str,
    enabled: bool,
    actor: str = "admin",
) -> dict[str, Any] | None:
    """Persist integration enabled state to Clio KV with fail-soft logging."""
    try:
        existing = await get_item(APP_PARTITION, integration_id)
        current = dict(existing) if isinstance(existing, dict) else {}
        state = {
            **current,
            "id": integration_id,
            "enabled": bool(enabled),
            "updated_at": _now(),
            "updated_by": actor,
        }
        payload = {key: value for key, value in state.items() if key != "id"}
        saved = await put_item(APP_PARTITION, integration_id, **payload)
    except Exception as exc:  # noqa: BLE001 — fail soft on Clio errors
        logger.error(
            "failed to persist integration state %s enabled=%s: %s",
            integration_id,
            enabled,
            exc,
        )
        return None
    if isinstance(saved, dict):
        state = {**state, **saved, "id": integration_id}
    logger.info(
        "integration state persisted: id=%s enabled=%s actor=%s",
        integration_id,
        bool(enabled),
        actor,
    )
    return state


get_integration = get_integration_state
get_integration_enabled = get_integration_state
set_integration_enabled = set_integration_state
