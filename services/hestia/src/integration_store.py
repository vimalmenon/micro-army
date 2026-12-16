"""Clio-backed integration settings and notification tests."""

import logging
from copy import deepcopy
from datetime import datetime, timezone
from json import JSONDecodeError
from typing import Any

from athena_client import UpstreamError
from clio_client import get_item, put_item, query_items
from httpx import HTTPError
from push import send_notification, send_test_notification

logger = logging.getLogger(__name__)

APP_PARTITION = "integrations"
DEFAULT_INTEGRATIONS = (
    {
        "id": "webpush",
        "name": "Web Push",
        "type": "webpush",
        "description": "Browser web-push notifications for admins",
        "enabled": True,
        "config": {},
    },
    {
        "id": "telegram",
        "name": "Telegram",
        "type": "telegram",
        "description": "Telegram bot notification channel",
        "enabled": False,
        "config": {},
    },
    {
        "id": "email",
        "name": "Email",
        "type": "email",
        "description": "SMTP email notification channel",
        "enabled": False,
        "config": {},
    },
)
_DEFAULTS_BY_ID = {item["id"]: item for item in DEFAULT_INTEGRATIONS}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize(item: dict | None, default: dict | None = None) -> dict:
    fields = {**(default or {}), **(item or {})}
    config = fields.get("config")
    return {
        **{
            key: str(fields.get(key) or "")
            for key in ("id", "name", "type", "description")
        },
        "enabled": bool(fields.get("enabled", True)),
        "config": deepcopy(config) if isinstance(config, dict) else {},
        **{
            key: None if fields.get(key) is None else str(fields[key])
            for key in ("created_at", "updated_at", "updated_by")
        },
    }


async def read_integration(integration_id: str) -> dict | None:
    try:
        stored = await get_item(APP_PARTITION, integration_id)
    except Exception as exc:
        logger.warning("failed to read integration %s: %s", integration_id, exc)
        stored = None
    default = _DEFAULTS_BY_ID.get(integration_id)
    if stored is None and default is None:
        return None
    return _normalize({**(stored or {}), "id": integration_id}, default)


get_integration = read_integration


async def list_integrations() -> list[dict]:
    try:
        items = await query_items(APP_PARTITION)
    except Exception as exc:
        logger.warning("failed to list integrations: %s", exc)
        items = []
    stored = {str(item["id"]): item for item in items if item.get("id")}
    defaults = [
        _normalize(stored.pop(integration_id, None), default)
        for integration_id, default in _DEFAULTS_BY_ID.items()
    ]
    return defaults + [_normalize(stored[key]) for key in sorted(stored)]


async def upsert_integration(
    integration_id: str,
    *,
    name: str | None = None,
    type: str | None = None,
    description: str | None = None,
    enabled: bool | None = None,
    config: dict[str, Any] | None = None,
    actor: str = "admin",
) -> dict:
    if not isinstance(integration_id, str) or not integration_id.strip():
        raise ValueError("integration_id is required")
    if config is not None and not isinstance(config, dict):
        raise ValueError("config must be a dict")
    integration_id = integration_id.strip()
    default = _DEFAULTS_BY_ID.get(
        integration_id,
        {
            "id": integration_id,
            "name": integration_id,
            "type": "webhook",
            "enabled": False,
        },
    )
    try:
        stored = await get_item(APP_PARTITION, integration_id)
        item = _normalize(stored, default)
        item.pop("id")
        updates = {
            "name": name,
            "type": type,
            "description": description,
            "enabled": bool(enabled) if enabled is not None else None,
            "config": config,
        }
        item.update({key: value for key, value in updates.items() if value is not None})
        now = _now()
        item.update(
            created_at=item["created_at"] or now, updated_at=now, updated_by=actor
        )
        saved = await put_item(APP_PARTITION, integration_id, **item)
    except (HTTPError, JSONDecodeError) as exc:
        logger.warning("failed to persist integration %s: %s", integration_id, exc)
        raise UpstreamError("Clio integration write failed") from exc
    return _normalize({**(saved or {}), "id": integration_id}, item)


async def set_integration_enabled(
    integration_id: str, enabled: bool, actor: str = "admin"
) -> dict:
    if await read_integration(integration_id) is None:
        raise ValueError(f"unknown integration: {integration_id}")
    return await upsert_integration(integration_id, enabled=bool(enabled), actor=actor)


async def test_integration(integration_id: str) -> dict:
    record = await read_integration(integration_id)
    if record is None:
        raise ValueError(f"unknown integration: {integration_id}")

    tested_at = _now()
    name = record.get("name") or integration_id
    try:
        if record.get("type") == "webpush" or record.get("id") == "webpush":
            details = await send_test_notification()
        else:
            details = await send_notification(
                f"Integration test: {name}",
                "Test notification from Hestia integration settings",
                None,
            )
        if not isinstance(details, dict):
            details = {"result": details}
        failed = int(details.get("failed", 0) or 0)
        error = details.get("error")
        success = failed == 0 and not error
        message = (
            f"{name} test notification: {details.get('sent', 0)} sent, {failed} failed"
        )
        if error:
            message = f"{message}: {error}"
    except Exception as exc:
        logger.warning("integration test failed for %s: %s", integration_id, exc)
        success = False
        message = f"Integration test failed: {exc}"
        details = {"error": str(exc)}
    return {
        "integration_id": integration_id,
        "success": success,
        "message": message,
        "details": details,
        "tested_at": tested_at,
    }
