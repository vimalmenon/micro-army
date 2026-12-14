"""Screenshot library persistence in Clio (app='screenshots')."""

import logging
import uuid
from datetime import datetime, timezone

import httpx
from shared.correlation import correlation_headers

from atlas_client import delete_image
from config import settings

logger = logging.getLogger(__name__)


async def save_screenshot(
    name: str,
    scene: str,
    website: str,
    s3_key: str | None = None,
    url: str | None = None,
    source_url: str | None = None,
    viewport: str = "",
    scope: str = "",
) -> dict:
    """Persist a screenshot record. Returns the record dict (without 'app')."""
    record = {
        "app": "screenshots",
        "id": uuid.uuid4().hex[:12],
        "name": name,
        "scene": scene,
        "website": website,
        "viewport": viewport,
        "scope": scope,
        "s3_key": s3_key,
        "url": url,
        "source_url": source_url,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    clio = settings.clio_svc_url.rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                f"{clio}/vimal/item", json=record, headers=correlation_headers()
            )
        if resp.status_code != 200:
            logger.error("clio save screenshot returned %s: %s", resp.status_code, resp.text[:200])
            raise RuntimeError(f"clio returned {resp.status_code}")
    except Exception as exc:  # noqa: BLE001 — still return the record so the caller can proceed
        logger.warning("failed to persist screenshot record: %s", exc)

    return {k: v for k, v in record.items() if k != "app"}


async def get_screenshot(screenshot_id: str) -> dict | None:
    """Return one screenshot record, or None when it does not exist or cannot be fetched."""
    clio = settings.clio_svc_url.rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                f"{clio}/vimal/item/screenshots",
                params={"id": screenshot_id},
                headers=correlation_headers(),
            )
        if resp.status_code == 404:
            return None
        if resp.status_code != 200:
            logger.warning(
                "clio get screenshot returned %s: %s",
                resp.status_code,
                resp.text[:200],
            )
            return None
        item = resp.json().get("item")
        if not item:
            return None
        return {k: v for k, v in item.items() if k != "app"}
    except Exception as exc:  # noqa: BLE001
        logger.warning("failed to get screenshot: %s", exc)
        return None


async def list_screenshots(
    page: str | None = None,
    viewport: str | None = None,
    since: str | None = None,
) -> list[dict]:
    """Return filtered screenshot records, newest first."""
    clio = settings.clio_svc_url.rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                f"{clio}/vimal/scan",
                json={
                    "filter_expression": "#app = :app_val",
                    "expression_attr_values": {":app_val": "screenshots"},
                    "expression_attr_names": {"#app": "app"},
                    "limit": 200,
                },
                headers=correlation_headers(),
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning("failed to list screenshots: %s", exc)
        return []

    if resp.status_code != 200:
        logger.error("clio scan screenshots returned %s: %s", resp.status_code, resp.text[:200])
        return []

    items = resp.json().get("items", [])
    items.sort(key=lambda item: item.get("created_at", ""), reverse=True)

    if page is not None:
        page_filter = page.lower()
        items = [
            item
            for item in items
            if page_filter in (item.get("source_url") or "").lower()
        ]

    if viewport is not None:
        viewport_filter = viewport.lower()
        items = [
            item
            for item in items
            if (item.get("viewport") or "").lower() == viewport_filter
        ]

    if since is not None:
        items = [item for item in items if item.get("created_at", "") >= since]

    return [{k: v for k, v in item.items() if k != "app"} for item in items]


async def delete_screenshot(screenshot_id: str) -> bool:
    """Delete a screenshot record and best-effort delete its image.

    Returns True when the record was deleted, False when it does not exist.
    """
    item = await get_screenshot(screenshot_id)
    if item is None:
        return False

    clio = settings.clio_svc_url.rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.delete(
                f"{clio}/vimal/item/screenshots",
                params={"id": screenshot_id},
                headers=correlation_headers(),
            )
        if resp.status_code != 200:
            logger.warning(
                "clio delete screenshot returned %s: %s",
                resp.status_code,
                resp.text[:200],
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning("failed to delete screenshot record: %s", exc)

    if item.get("s3_key"):
        await delete_image(item["s3_key"])
    return True
