"""Athena (wiki) client for reading and publishing knowledge articles."""

import logging
from typing import Any
from urllib.parse import quote

import httpx
from athena_models import (
    KnowledgeArticle,
    KnowledgeListResponse,
    PublishKnowledgeRequest,
    PublishKnowledgeResponse,
)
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
    """Fetch a single wiki article by id, returning empty on upstream failure."""
    try:
        url = f"{settings.athena_svc_url.rstrip('/')}/wiki/{quote(article_id, safe='')}"
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url, headers=correlation_headers())

        if resp.status_code != 200:
            logger.warning(
                "athena get article returned %s: %s", resp.status_code, resp.text[:300]
            )
            return {"title": "", "content": "", "tags": []}

        return resp.json()
    except Exception as exc:
        logger.warning("athena get article failed for %s: %s", article_id, exc)
        return {"title": "", "content": "", "tags": []}


async def list_knowledge() -> KnowledgeListResponse:
    """List validated wiki articles, returning a degraded result on upstream failure."""
    try:
        url = f"{settings.athena_svc_url.rstrip('/')}/wiki"
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url, headers=correlation_headers())

        if resp.status_code != 200:
            logger.error(
                "athena list knowledge returned %s: %s", resp.status_code, resp.text[:300]
            )
            return KnowledgeListResponse(articles=[], count=0, degraded=True)

        data = resp.json()
        raw = data.get("articles", []) if isinstance(data, dict) else []
        articles = [
            KnowledgeArticle.model_validate(item)
            for item in raw
            if isinstance(item, dict)
        ]
        return KnowledgeListResponse(
            articles=articles, count=len(articles), degraded=False
        )
    except Exception as exc:
        logger.error("athena list knowledge failed: %s", exc)
        return KnowledgeListResponse(articles=[], count=0, degraded=True)


async def publish_knowledge(
    article: PublishKnowledgeRequest | dict[str, Any] | None = None, **fields: Any
) -> PublishKnowledgeResponse:
    """Publish a validated wiki article, returning a degraded result on upstream failure."""
    if isinstance(article, PublishKnowledgeRequest):
        request = article
    elif isinstance(article, dict):
        request = PublishKnowledgeRequest(**article)
    else:
        request = PublishKnowledgeRequest(**fields)

    try:
        url = f"{settings.athena_svc_url.rstrip('/')}/wiki"
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                url, headers=correlation_headers(), json=request.model_dump()
            )

        if resp.status_code not in (200, 201):
            logger.error(
                "athena publish knowledge returned %s: %s",
                resp.status_code,
                resp.text[:300],
            )
            return PublishKnowledgeResponse(article=None, published=False, degraded=True)

        data = resp.json()
        saved = KnowledgeArticle.model_validate(data) if isinstance(data, dict) else None
        return PublishKnowledgeResponse(
            article=saved, published=saved is not None, degraded=False
        )
    except Exception as exc:
        logger.error("athena publish knowledge failed: %s", exc)
        return PublishKnowledgeResponse(article=None, published=False, degraded=True)
