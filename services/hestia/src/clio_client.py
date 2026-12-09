"""Clio client — write wiki articles for the AI Product Owner."""

import logging
from datetime import datetime, timezone

import httpx
from shared.correlation import correlation_headers

from athena_client import UpstreamError
from config import settings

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
        logger.error("clio put article returned %s: %s", resp.status_code, resp.text[:300])
        raise UpstreamError(f"clio put article returned {resp.status_code}")

    data = resp.json()
    return data.get("item", item)
