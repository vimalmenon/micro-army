"""Web push subscription + VAPID key management."""

import asyncio
import base64
import hashlib
import json
import logging
from datetime import datetime, timezone

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from pywebpush import WebPushException, webpush
from shared.correlation import correlation_headers

from athena_client import UpstreamError
from clio_client import get_item, put_item, query_items
from config import settings

logger = logging.getLogger(__name__)


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def generate_vapid_keys() -> dict:
    """Generate a fresh VAPID EC P-256 key pair (RFC 8292 encoding)."""
    key = ec.generate_private_key(ec.SECP256R1())
    return {
        "private_key": _b64url(
            key.private_bytes(
                serialization.Encoding.DER,
                serialization.PrivateFormat.TraditionalOpenSSL,
                serialization.NoEncryption(),
            )
        ),
        "public_key": _b64url(
            key.public_key().public_bytes(
                serialization.Encoding.X962,
                serialization.PublicFormat.UncompressedPoint,
            )
        ),
    }


async def get_vapid_keys() -> dict:
    """Return the persisted VAPID key pair, generating + persisting on first use."""
    item = await get_item("push", "vapid")
    if item and item.get("private_key") and item.get("public_key"):
        return {
            "private_key": item["private_key"],
            "public_key": item["public_key"],
        }

    logger.warning("VAPID keys missing; generating a new key pair")
    keys = generate_vapid_keys()
    await put_item("push", "vapid", **keys)
    return keys


async def get_vapid_public_key() -> str:
    return (await get_vapid_keys())["public_key"]


async def send_notification(
    title: str,
    body: str,
    url: str | None = None,
) -> dict:
    """Send a web-push notification to every stored subscription."""
    subscriptions = await query_items("push", id_prefix="sub:")

    if not subscriptions:
        return {"sent": 0, "failed": 0, "results": []}

    vapid_keys = await get_vapid_keys()

    data = {"title": title, "body": body}
    if url is not None:
        data["url"] = url

    results = []
    for item in subscriptions:
        endpoint = item["endpoint"]
        subscription_info = {
            "endpoint": endpoint,
            "keys": {
                "p256dh": item["p256dh"],
                "auth": item["auth"],
            },
        }
        try:
            await asyncio.to_thread(
                webpush,
                subscription_info=subscription_info,
                data=json.dumps(data),
                vapid_private_key=vapid_keys["private_key"],
                vapid_claims={"sub": settings.vapid_subject},
                timeout=10,
            )
        except WebPushException as exc:
            results.append({"endpoint": endpoint, "ok": False, "error": str(exc)})
        else:
            results.append({"endpoint": endpoint, "ok": True})

    sent = sum(1 for result in results if result["ok"])
    return {
        "sent": sent,
        "failed": len(results) - sent,
        "results": results,
    }


async def send_test_notification() -> dict:
    """Send a default test notification to every stored subscription."""
    return await send_notification(
        "Complete Automate — Test notification",
        "This is a test notification from the admin console. You're all set!",
    )


async def save_subscription(
    endpoint: str,
    p256dh: str,
    auth: str,
    user_agent: str = "",
) -> dict:
    """Persist a browser PushSubscription, deduped by endpoint hash."""
    sub_id = "sub:" + hashlib.sha256(endpoint.encode()).hexdigest()[:24]
    created_at = datetime.now(timezone.utc).isoformat()
    await put_item(
        "push",
        sub_id,
        endpoint=endpoint,
        p256dh=p256dh,
        auth=auth,
        user_agent=user_agent,
        created_at=created_at,
    )
    return {"id": sub_id, "endpoint": endpoint, "created_at": created_at}


async def list_subscriptions() -> list[dict]:
    """List stored push subscriptions, newest-first."""
    items = await query_items("push", id_prefix="sub:")
    subscriptions = [
        {
            "id": item.get("id", ""),
            "endpoint": item.get("endpoint", ""),
            "created_at": item.get("created_at"),
            "user_agent": item.get("user_agent", ""),
        }
        for item in items
    ]
    subscriptions.sort(key=lambda item: item.get("created_at") or "", reverse=True)
    return subscriptions


async def delete_subscription(sub_id: str) -> bool:
    """Delete a push subscription by id. Returns True on 200, False on 404."""
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item/push"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.delete(
            url,
            params={"id": sub_id},
            headers=correlation_headers(),
        )

    if resp.status_code == 404:
        return False
    if resp.status_code != 200:
        logger.error(
            "clio delete push subscription returned %s: %s",
            resp.status_code,
            resp.text[:300],
        )
        raise UpstreamError(f"clio delete push subscription returned {resp.status_code}")
    return True


async def delete_notification(notification_id: str) -> bool:
    """Delete a recorded notification by id. Returns True on 200, False on 404."""
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item/notifications"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.delete(
            url,
            params={"id": notification_id},
            headers=correlation_headers(),
        )

    if resp.status_code == 404:
        return False
    if resp.status_code != 200:
        logger.error(
            "clio delete notification returned %s: %s",
            resp.status_code,
            resp.text[:300],
        )
        raise UpstreamError(f"clio delete notification returned {resp.status_code}")
    return True


async def record_notification(title: str, body: str, sender: str) -> dict:
    """Record a sent custom notification in the Clio notification history."""
    created_at = datetime.now(timezone.utc).isoformat()
    notification_id = (
        "ntf:"
        + hashlib.sha256(
            f"{created_at}:{title}:{body}:{sender}".encode()
        ).hexdigest()[:20]
    )
    await put_item(
        "notifications",
        notification_id,
        title=title,
        body=body,
        sender=sender,
        created_at=created_at,
    )
    return {
        "id": notification_id,
        "title": title,
        "body": body,
        "sender": sender,
        "created_at": created_at,
    }


async def list_notifications(limit: int = 50) -> list[dict]:
    """List recorded custom notifications, newest-first."""
    items = await query_items("notifications")
    notifications = [
        {
            "id": item.get("id", ""),
            "title": item.get("title", ""),
            "body": item.get("body", ""),
            "sender": item.get("sender", ""),
            "created_at": item.get("created_at"),
        }
        for item in items
    ]
    notifications.sort(
        key=lambda item: item.get("created_at") or "",
        reverse=True,
    )
    return notifications[:limit]
