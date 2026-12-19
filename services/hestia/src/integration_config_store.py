"""Clio KV persistence for integration config records with enable/disable toggles."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from clio_client import get_item, put_item
from integration_config_models import IntegrationConfig, build_integration_config

logger = logging.getLogger(__name__)

APP_PARTITION = "integration-config"


def _now() -> str:
    """Return the current UTC time as an ISO 8601 string."""
    return datetime.now(timezone.utc).isoformat()


async def read_integration_config(integration_id: str) -> IntegrationConfig | None:
    """Read an integration config record from Clio KV, failing soft on errors."""
    if not isinstance(integration_id, str) or not integration_id.strip():
        raise ValueError("integration_id is required")
    key = integration_id.strip()
    try:
        stored = await get_item(APP_PARTITION, key)
    except Exception as exc:  # noqa: BLE001 — Clio failures degrade fail-soft
        logger.error("failed to read integration config %s: %s", key, exc)
        return None
    if not isinstance(stored, dict):
        return None
    try:
        return IntegrationConfig(
            **{**stored, "id": key, "app": APP_PARTITION},
        )
    except Exception as exc:  # noqa: BLE001 — malformed persisted records degrade soft
        logger.error("failed to parse integration config %s: %s", key, exc)
        return None


async def upsert_integration_config(
    integration_id: str,
    *,
    name: str | None = None,
    enabled: bool | None = None,
    config: dict[str, Any] | None = None,
    actor: str = "admin",
) -> IntegrationConfig | None:
    """Create or update an integration config via Clio put_item, failing soft.

    Sets ``created_at`` on create, preserves it on update, refreshes
    ``updated_at``/``updated_by``, logs logger.info on upsert, and catches Clio
    failures with logger.error returning None.
    """
    if not isinstance(integration_id, str) or not integration_id.strip():
        raise ValueError("integration_id is required")
    if config is not None and not isinstance(config, dict):
        raise ValueError("config must be a dict")
    key = integration_id.strip()
    try:
        existing = await get_item(APP_PARTITION, key)
        existing = existing if isinstance(existing, dict) else {}
        now = _now()
        record = build_integration_config(
            id=key,
            name=name if name is not None else str(existing.get("name") or key),
            app=APP_PARTITION,
            enabled=(
                bool(enabled)
                if enabled is not None
                else bool(existing.get("enabled", True))
            ),
            config=(
                dict(config)
                if config is not None
                else (
                    dict(existing["config"])
                    if isinstance(existing.get("config"), dict)
                    else {}
                )
            ),
            actor=actor,
            created_at=str(existing.get("created_at") or now),
            updated_at=now,
            updated_by=actor,
        )
        payload = record.model_dump(exclude={"id", "app"})
        saved = await put_item(APP_PARTITION, key, **payload)
    except Exception as exc:  # noqa: BLE001 — Clio failures degrade fail-soft
        logger.error("failed to upsert integration config %s: %s", key, exc)
        return None
    logger.info("upserted integration config %s", key)
    if isinstance(saved, dict):
        merged = {**payload, **saved, "id": key, "app": APP_PARTITION}
        record = IntegrationConfig(**merged)
    return record


async def enable_integration(
    integration_id: str, actor: str = "admin"
) -> IntegrationConfig | None:
    """Enable an integration through the shared upsert path, failing soft."""
    try:
        return await upsert_integration_config(
            integration_id, enabled=True, actor=actor
        )
    except Exception as exc:  # noqa: BLE001 — enable must degrade fail-soft
        logger.error("failed to enable integration %s: %s", integration_id, exc)
        return None


async def disable_integration(
    integration_id: str, actor: str = "admin"
) -> IntegrationConfig | None:
    """Disable an integration through the shared upsert path, failing soft."""
    try:
        return await upsert_integration_config(
            integration_id, enabled=False, actor=actor
        )
    except Exception as exc:  # noqa: BLE001 — disable must degrade fail-soft
        logger.error("failed to disable integration %s: %s", integration_id, exc)
        return None


# Compatibility aliases for sibling stories / callers using the longer names.
upsert_integration = upsert_integration_config
read_integration = read_integration_config
enable_integration_config = enable_integration
disable_integration_config = disable_integration
