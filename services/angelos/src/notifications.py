"""Best-effort hestia web-push for angelos, gated by optional settings; never raises."""

import logging
from collections import OrderedDict

import httpx
from config import settings

from shared.correlation import correlation_headers

logger = logging.getLogger(__name__)

_MAX_REMEMBERED_MESSAGE_IDS = 1024
_NOTIFIED_MESSAGE_IDS: OrderedDict[str, None] = OrderedDict()


def _remember_notified(message_id: str | None) -> None:
    if message_id:
        _NOTIFIED_MESSAGE_IDS[message_id] = None
        _NOTIFIED_MESSAGE_IDS.move_to_end(message_id)
        while len(_NOTIFIED_MESSAGE_IDS) > _MAX_REMEMBERED_MESSAGE_IDS:
            _NOTIFIED_MESSAGE_IDS.popitem(last=False)


def _reset_notification_dedupe() -> None:
    _NOTIFIED_MESSAGE_IDS.clear()


async def _get_clio_subscriber_count() -> int:
    """Count Hestia push subscribers via Clio's query endpoint."""
    payload = {
        "key_condition_expression": "app = :app AND begins_with(id, :prefix)",
        "expression_attr_values": {":app": "push", ":prefix": "sub:"},
    }
    url = f"{settings.dynamo_svc_url.rstrip('/')}/vimal/query"
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.post(url, json=payload, headers=correlation_headers())
    except (httpx.RequestError, httpx.InvalidURL) as exc:
        logger.warning("clio subscriber count lookup failed: %s", exc)
        return 0

    if resp.status_code >= 400:
        logger.warning(
            "clio push query returned %s; assuming 0 subscribers", resp.status_code
        )
        return 0

    try:
        data = resp.json()
    except ValueError:
        logger.warning(
            "clio subscriber count returned invalid JSON; assuming 0 subscribers"
        )
        return 0

    items = data.get("items") if isinstance(data, dict) else data
    if not isinstance(items, list):
        logger.warning(
            "clio subscriber count returned unexpected payload; assuming 0 subscribers"
        )
        return 0
    return len(items)


async def get_hestia_subscriber_count() -> int:
    """Return the current Hestia push subscriber count, or 0 when unavailable."""
    if not settings.notifications_enabled:
        return 0

    endpoint = f"{settings.hestia_svc_url.rstrip('/')}/api/v1/push/subscriptions"
    headers = {**correlation_headers(), "X-API-Key": settings.hestia_api_key}
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(endpoint, headers=headers)
    except (httpx.RequestError, httpx.InvalidURL) as exc:
        logger.warning("hestia subscriber count lookup failed: %s", exc)
        return 0

    if resp.status_code in (401, 403):
        logger.warning(
            "hestia push/subscriptions returned %s; falling back to Clio lookup",
            resp.status_code,
        )
        return await _get_clio_subscriber_count()

    if resp.status_code >= 400:
        logger.warning(
            "hestia push/subscriptions returned %s; assuming 0 subscribers",
            resp.status_code,
        )
        return 0

    try:
        data = resp.json()
    except ValueError:
        logger.warning(
            "hestia subscriber count returned invalid JSON; assuming 0 subscribers"
        )
        return 0

    items = data.get("items") if isinstance(data, dict) else data
    if not isinstance(items, list):
        logger.warning(
            "hestia subscriber count returned unexpected payload; assuming 0 subscribers"
        )
        return 0
    return len(items)


async def send_contact_notification(
    title: str, body: str, url: str | None = None, message_id: str | None = None
) -> bool:
    if not settings.notifications_enabled:
        return False
    if message_id in _NOTIFIED_MESSAGE_IDS:
        return False

    try:
        endpoint = f"{settings.hestia_svc_url.rstrip('/')}/api/v1/push/send"
        payload = {"title": title, "body": body}
        if url is not None:
            payload["url"] = url
        if message_id is not None:
            payload["message_id"] = message_id
        headers = {**correlation_headers(), "X-API-Key": settings.hestia_api_key}

        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.post(endpoint, json=payload, headers=headers)

        if resp.status_code >= 400:
            logger.warning(
                "hestia push/send returned %s; notification skipped", resp.status_code
            )
            return False
        if not 200 <= resp.status_code < 300:
            return False

        try:
            data = resp.json()
        except Exception:
            data = {}
        _remember_notified(message_id)
        return not (isinstance(data, dict) and data.get("sent") == 0)
    except Exception as exc:
        logger.warning("hestia push/send failed: %s", exc)
        return False
