import logging

import httpx
from config import settings

logger = logging.getLogger(__name__)


async def trigger_capture_suggestions(screenshot_id: str) -> None:
    screenshot_id = screenshot_id.strip()
    if not screenshot_id:
        return
    key = (settings.hestia_api_key or "").strip()
    if not key:
        logger.info(
            "HESTIA_API_KEY not configured; skipping capture suggestions for %s",
            screenshot_id,
        )
        return

    url = f"{settings.hestia_svc_url.rstrip('/')}/api/v1/internal/capture-suggestions"
    try:
        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(
                url, json={"screenshot_id": screenshot_id}, headers={"X-API-Key": key}
            )
        if resp.status_code not in (200, 201, 202):
            logger.warning(
                "capture suggestions for %s returned %s: %s",
                screenshot_id,
                resp.status_code,
                resp.text[:200],
            )
    except Exception as exc:
        logger.warning(
            "capture suggestions trigger failed for %s: %s", screenshot_id, exc
        )
