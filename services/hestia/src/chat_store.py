"""Clio-backed persistence for Sophia chat history."""

import logging
import uuid
from datetime import datetime, timezone

import httpx
from shared.correlation import correlation_headers

from athena_client import UpstreamError
from config import settings

logger = logging.getLogger(__name__)

APP_PARTITION = "chat"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


async def _put(item: dict) -> dict:
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(url, json=item, headers=correlation_headers())
    if resp.status_code != 200:
        logger.error("clio put chat returned %s: %s", resp.status_code, resp.text[:300])
        raise UpstreamError(f"clio put chat returned {resp.status_code}")
    return resp.json().get("item", item)


async def save_thread(question: str, answer: str, sources: list[dict]) -> dict:
    """Persist one Sophia question and answer."""
    item = {
        "app": APP_PARTITION,
        "id": uuid.uuid4().hex[:12],
        "question": question,
        "answer": answer,
        "sources": sources,
        "created_at": _now(),
    }
    await _put(item)
    return item


async def list_threads(query: str | None = None) -> list[dict]:
    """Return chat threads, optionally filtered by question or answer."""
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
        logger.error("clio scan chat returned %s: %s", resp.status_code, resp.text[:300])
        raise UpstreamError(f"clio scan chat returned {resp.status_code}")

    items = resp.json().get("items", [])
    if query:
        needle = query.casefold()
        items = [
            item
            for item in items
            if needle in item.get("question", "").casefold()
            or needle in item.get("answer", "").casefold()
        ]

    items.sort(key=lambda item: item.get("created_at", ""), reverse=True)
    return items


async def get_thread(thread_id: str) -> dict | None:
    """Return one chat thread, or None when it does not exist."""
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item/{APP_PARTITION}"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(
            url,
            params={"id": thread_id},
            headers=correlation_headers(),
        )
    if resp.status_code == 404:
        return None
    if resp.status_code != 200:
        logger.error("clio get chat returned %s: %s", resp.status_code, resp.text[:300])
        raise UpstreamError(f"clio get chat returned {resp.status_code}")
    return resp.json().get("item")
