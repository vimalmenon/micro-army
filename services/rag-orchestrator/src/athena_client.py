"""Athena (wiki) client — search and fetch articles for RAG context."""

import logging
from urllib.parse import quote

import httpx
from config import settings

from shared.correlation import correlation_headers

logger = logging.getLogger(__name__)


class UpstreamError(Exception):
    """Raised when an upstream service returns a non-200 response."""


async def list_articles() -> list[dict]:
    """Fetch all wiki articles from Athena."""
    url = f"{settings.athena_svc_url.rstrip('/')}/wiki"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(url, headers=correlation_headers())

    if resp.status_code != 200:
        logger.error(
            "athena list articles returned %s: %s", resp.status_code, resp.text[:300]
        )
        raise UpstreamError(f"athena list articles returned {resp.status_code}")

    data = resp.json()
    return data.get("articles", [])


async def search_articles(query: str, limit: int) -> list[dict]:
    """Search the Athena wiki for articles matching the query.

    Returns the top `limit` matching articles (each a dict with id/title/content/tags).
    """
    url = f"{settings.athena_svc_url.rstrip('/')}/wiki/search/{quote(query, safe='')}"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(url, headers=correlation_headers())

    if resp.status_code != 200:
        logger.error("athena search returned %s: %s", resp.status_code, resp.text[:300])
        raise UpstreamError(f"athena search returned {resp.status_code}")

    data = resp.json()
    return data.get("articles", [])[:limit]


async def get_article(article_id: str) -> dict:
    """Fetch a single wiki article by id."""
    url = f"{settings.athena_svc_url.rstrip('/')}/wiki/{quote(article_id, safe='')}"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(url, headers=correlation_headers())

    if resp.status_code != 200:
        logger.error(
            "athena get article returned %s: %s", resp.status_code, resp.text[:300]
        )
        raise UpstreamError(f"athena get article returned {resp.status_code}")

    return resp.json()
