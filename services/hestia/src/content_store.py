"""Content store — DynamoDB-backed persistence for phased content items (via Clio).

Single-table design: every content item lives under ``app="content"`` with a
``id`` sort key. Clio's ``POST /vimal/item`` is an upsert (same as wiki
articles), and ``/vimal/scan`` queries by partition key.
"""

import logging
import uuid
from datetime import datetime, timezone

import httpx
from shared.correlation import correlation_headers

from athena_client import UpstreamError
from config import settings

logger = logging.getLogger(__name__)

APP_PARTITION = "content"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


async def _put(item: dict) -> dict:
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(url, json=item, headers=correlation_headers())
    if resp.status_code != 200:
        logger.error("clio put content returned %s: %s", resp.status_code, resp.text[:300])
        raise UpstreamError(f"clio put content returned {resp.status_code}")
    return resp.json().get("item", item)


async def create_item(kind: str, topic: str, angle: str, **settings_fields) -> dict:
    """Create a new idea-phase content item (kind = 'blog' | 'script')."""
    now = _now()
    item = {
        "app": APP_PARTITION,
        "id": uuid.uuid4().hex[:12],
        "kind": kind,
        "phase": "idea",
        "topic": topic,
        "angle": angle,
        "audience": settings_fields.get("audience", "general"),
        "tone": settings_fields.get("tone", "professional"),
        "length": settings_fields.get("length", ""),
        "brief": None,
        "outline": [],
        "draft": None,
        "metadata": None,
        "sources": [],
        "error": None,
        "created_at": now,
        "updated_at": now,
    }
    await _put(item)
    return item


async def get_item(item_id: str) -> dict | None:
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item/{APP_PARTITION}"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(url, params={"id": item_id}, headers=correlation_headers())
    if resp.status_code == 404:
        return None
    if resp.status_code != 200:
        logger.error("clio get content returned %s: %s", resp.status_code, resp.text[:300])
        raise UpstreamError(f"clio get content returned {resp.status_code}")
    return resp.json().get("item")


async def list_items(kind: str | None = None, phase: str | None = None) -> list[dict]:
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/scan"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(
            url,
            json={
                "filter_expression": "#app = :app_val",
                "expression_attr_values": {":app_val": APP_PARTITION},
                "expression_attr_names": {"#app": "app"},
                "limit": 200,
            },
            headers=correlation_headers(),
        )
    if resp.status_code != 200:
        logger.error("clio scan content returned %s: %s", resp.status_code, resp.text[:300])
        raise UpstreamError(f"clio scan content returned {resp.status_code}")
    items = resp.json().get("items", [])
    if kind:
        items = [i for i in items if i.get("kind") == kind]
    if phase:
        items = [i for i in items if i.get("phase") == phase]
    items.sort(key=lambda i: i.get("updated_at", ""), reverse=True)
    return items


async def update_item(item_id: str, **fields) -> dict:
    item = await get_item(item_id)
    if item is None:
        raise UpstreamError(f"content item {item_id} not found")
    item.update(fields)
    item["updated_at"] = _now()
    await _put(item)
    return item


async def delete_item(item_id: str) -> bool:
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item/{APP_PARTITION}"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.delete(url, params={"id": item_id}, headers=correlation_headers())
    if resp.status_code == 404:
        return False
    if resp.status_code != 200:
        logger.error("clio delete content returned %s: %s", resp.status_code, resp.text[:300])
        raise UpstreamError(f"clio delete content returned {resp.status_code}")
    return True
