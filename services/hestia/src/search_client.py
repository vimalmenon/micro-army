"""DeepSeek Search API client — web research for the script writer."""

import logging

import httpx

from athena_client import UpstreamError
from config import settings

logger = logging.getLogger(__name__)


async def search(query: str, max_results: int = 5) -> list[dict]:
    """Return [{title, url, content}] from the DeepSeek Search API.

    Returns [] (with a warning) when the DeepSeek API key is not configured, so
    the pipeline can still run (unvalidated) before creds exist.
    """
    if not settings.deepseek_api_key:
        logger.warning(
            "DeepSeek Search not configured (DEEPSEEK_API_KEY empty); returning no sources"
        )
        return []

    url = settings.deepseek_search_base_url.rstrip("/")
    payload = {
        "query": query,
        "count": min(max_results, 50),
    }
    headers = {
        "Authorization": f"Bearer {settings.deepseek_api_key}",
        "Content-Type": "application/json",
    }
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(url, headers=headers, json=payload)

    if resp.status_code != 200:
        logger.error("search returned %s: %s", resp.status_code, resp.text[:300])
        raise UpstreamError(f"search returned {resp.status_code}")

    data = resp.json()
    return [
        {"title": r.get("title", ""), "url": r.get("url", ""), "content": r.get("summary", "")}
        for r in data.get("results", [])
    ]
