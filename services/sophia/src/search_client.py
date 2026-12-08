"""Google Custom Search JSON API client — web research for the script writer."""

import logging

import httpx

from athena_client import UpstreamError
from config import settings

logger = logging.getLogger(__name__)


async def search(query: str, max_results: int = 5) -> list[dict]:
    """Return [{title, url, content}] from Google Custom Search JSON API.

    Returns [] (with a warning) when the API key / search-engine id are not
    configured, so the pipeline can still run (unvalidated) before creds exist.
    """
    if not settings.google_search_api_key or not settings.google_search_cx:
        logger.warning(
            "Google Search not configured (GOOGLE_SEARCH_API_KEY/CX empty); returning no sources"
        )
        return []

    url = settings.google_search_base_url.rstrip("/")
    params = {
        "key": settings.google_search_api_key,
        "cx": settings.google_search_cx,
        "q": query,
        "num": min(max_results, 10),
    }
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(url, params=params)

    if resp.status_code != 200:
        logger.error("search returned %s: %s", resp.status_code, resp.text[:300])
        raise UpstreamError(f"search returned {resp.status_code}")

    data = resp.json()
    return [
        {"title": r.get("title", ""), "url": r.get("link", ""), "content": r.get("snippet", "")}
        for r in data.get("items", [])
    ]
