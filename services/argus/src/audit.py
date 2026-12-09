"""Audit log for uploads, persisted in Clio (app='uploads')."""

import logging
import uuid
from datetime import datetime, timezone

import httpx
from shared.correlation import correlation_headers

from config import settings

logger = logging.getLogger(__name__)


async def log_upload(
    name: str,
    success: bool,
    object_key: str = "",
    message: str = "",
    actor: str = "admin",
) -> None:
    """Persist an upload outcome in Clio. Fail-soft — never raises."""
    item = {
        "app": "uploads",
        "id": uuid.uuid4().hex[:12],
        "name": name,
        "success": success,
        "object_key": object_key,
        "message": message,
        "actor": actor,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    clio = settings.clio_svc_url.rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                f"{clio}/vimal/item", json=item, headers=correlation_headers()
            )
        if resp.status_code != 200:
            logger.error("clio audit returned %s: %s", resp.status_code, resp.text[:200])
    except Exception as exc:  # noqa: BLE001 — auditing must never break the request
        logger.warning("failed to write upload audit: %s", exc)
