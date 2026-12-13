"""Clio client — write wiki articles for the AI Product Owner."""

import logging
from datetime import datetime, timezone

import httpx
from athena_client import UpstreamError
from config import settings

from shared.correlation import correlation_headers

logger = logging.getLogger(__name__)


async def put_wiki_article(
    article_id: str, title: str, content: str, tags: list[str] | None = None
) -> dict:
    """Upsert a wiki article into Clio (app='wiki'), returning the saved item.

    Clio's DynamoDB put is an upsert, so writing the same ``app``+``id``
    overwrites the existing article (e.g. repeatedly updating ``product/roadmap``).
    """
    now = datetime.now(timezone.utc).isoformat()
    item = {
        "app": "wiki",
        "id": article_id,
        "title": title,
        "content": content,
        "tags": tags or [],
        "files": [],
        "author": "elara",
        "created_at": now,
        "updated_at": now,
    }
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(url, json=item, headers=correlation_headers())

    if resp.status_code != 200:
        logger.error(
            "clio put article returned %s: %s", resp.status_code, resp.text[:300]
        )
        raise UpstreamError(f"clio put article returned {resp.status_code}")

    data = resp.json()
    return data.get("item", item)


async def update_wiki_article(
    article_id: str,
    title: str | None = None,
    content: str | None = None,
    tags: list[str] | None = None,
) -> dict:
    """Partially update an existing wiki article in Clio."""
    existing = await get_item("wiki", article_id)
    if existing is None:
        raise UpstreamError(f"wiki article {article_id} not found")

    if title is not None:
        existing["title"] = title.strip()
    if content is not None:
        existing["content"] = content.strip()
    if tags is not None:
        existing["tags"] = tags
    existing["updated_at"] = datetime.now(timezone.utc).isoformat()

    return await put_item(
        "wiki",
        article_id,
        **{key: value for key, value in existing.items() if key not in ("app", "id")},
    )


async def get_item(app: str, id_: str) -> dict | None:
    """Read a Clio KV item by app+id; returns None on 404 or error."""
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item/{app}"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                url, params={"id": id_}, headers=correlation_headers()
            )
    except httpx.HTTPError as exc:
        logger.warning("clio get item failed: %s", exc)
        return None
    if resp.status_code == 404:
        return None
    if resp.status_code != 200:
        logger.warning("clio get item returned %s", resp.status_code)
        return None
    return resp.json().get("item")


async def put_item(app: str, id_: str, **fields) -> dict:
    """Upsert a Clio KV item by app+id."""
    item = {"app": app, "id": id_, **fields}
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(url, json=item, headers=correlation_headers())
    if resp.status_code != 200:
        logger.warning("clio put item returned %s", resp.status_code)
        raise UpstreamError(f"clio put item returned {resp.status_code}")
    return resp.json().get("item", item)


async def query_items(app: str, id_prefix: str | None = None) -> list[dict]:
    """Query Clio KV items by app and optional id prefix."""
    expression_attr_values = {":app": app}
    key_condition_expression = "app = :app"
    if id_prefix:
        key_condition_expression = "app = :app AND begins_with(id, :prefix)"
        expression_attr_values[":prefix"] = id_prefix
    payload = {
        "key_condition_expression": key_condition_expression,
        "expression_attr_values": expression_attr_values,
    }
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/query"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(url, json=payload, headers=correlation_headers())
    except httpx.HTTPError as exc:
        logger.warning("clio query items failed: %s", exc)
        return []
    if resp.status_code != 200:
        logger.warning("clio query items returned %s", resp.status_code)
        return []
    return resp.json().get("items", [])
