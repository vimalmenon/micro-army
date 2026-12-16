"""Best-effort hestia web-push for angelos, gated by optional settings; never raises."""

import logging

import httpx
from config import settings

from shared.correlation import correlation_headers

logger = logging.getLogger(__name__)


async def send_contact_notification(
    title: str, body: str, url: str | None = None
) -> bool:
    if not settings.notifications_enabled:
        return False

    try:
        endpoint = f"{settings.hestia_svc_url.rstrip('/')}/api/v1/push/send"
        payload = {"title": title, "body": body}
        if url is not None:
            payload["url"] = url
        headers = {**correlation_headers(), "X-API-Key": settings.hestia_api_key}

        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.post(endpoint, json=payload, headers=headers)

        if resp.status_code >= 400:
            logger.warning(
                "hestia push/send returned %s; notification skipped", resp.status_code
            )
            return False
        return 200 <= resp.status_code < 300
    except Exception as exc:
        logger.warning("hestia push/send failed: %s", exc)
        return False
