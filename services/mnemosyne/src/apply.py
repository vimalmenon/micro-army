"""Apply story-structure backfill placeholders to Clio KV records.

Before writing an acceptance-criteria placeholder, the existing record is
fetched by app + id; records that already carry acceptance criteria (including
a placeholder from an earlier run) are skipped, and the routine returns the
number of writes actually performed.
"""

import copy
import logging
import os
from datetime import datetime, timezone
from typing import Any

import httpx

from shared.correlation import correlation_headers

logger = logging.getLogger(__name__)

STORY_APP = "story"
PLACEHOLDER = "Acceptance criteria to be defined."
CLIO_URL = os.getenv("CLIO_SVC_URL", "http://clio:8000")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _story_id(story: dict[str, Any]) -> str:
    return str(story.get("identifier") or story.get("id") or "")


def _has_criteria(story: dict[str, Any]) -> bool:
    value = story.get("acceptance_criteria")
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple)):
        return any(str(item).strip() for item in value)
    return False


def _is_placeholder(story: dict[str, Any]) -> bool:
    value = story.get("acceptance_criteria")
    return isinstance(value, str) and PLACEHOLDER in value


async def query_items(app: str = STORY_APP) -> list[dict[str, Any]]:
    """Query Clio KV records for an app partition."""
    url = f"{CLIO_URL.rstrip('/')}/vimal/query"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(
            url,
            json={
                "key_condition_expression": "app = :app",
                "expression_attr_values": {":app": app},
            },
            headers=correlation_headers(),
        )
    if resp.status_code != 200:
        raise RuntimeError(f"clio query items returned {resp.status_code}")
    data = resp.json()
    items = data.get("items") if isinstance(data, dict) else None
    return (
        [item for item in items if isinstance(item, dict)]
        if isinstance(items, list)
        else []
    )


async def get_item(app: str, id_: str) -> dict[str, Any] | None:
    """Read one Clio KV record keyed by app + id; None when absent."""
    url = f"{CLIO_URL.rstrip('/')}/vimal/item/{app}"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(url, params={"id": id_}, headers=correlation_headers())
    if resp.status_code == 404:
        return None
    if resp.status_code != 200:
        raise RuntimeError(f"clio get item returned {resp.status_code}")
    data = resp.json()
    item = data.get("item") if isinstance(data, dict) else None
    if not isinstance(item, dict):
        raise RuntimeError("clio get item returned an invalid item")
    return item


async def put_item(item: dict[str, Any]) -> dict[str, Any]:
    """Write one record to Clio KV."""
    url = f"{CLIO_URL.rstrip('/')}/vimal/item"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(url, json=item, headers=correlation_headers())
    if resp.status_code != 200:
        raise RuntimeError(f"clio put item returned {resp.status_code}")
    data = resp.json()
    return data.get("item", item) if isinstance(data, dict) else item


async def apply_story_structure(
    stories: list[dict[str, Any]] | None = None,
) -> int:
    """Add acceptance-criteria placeholders and return the write count."""
    items = list(stories) if stories is not None else await query_items(STORY_APP)
    now = _now()
    writes = 0
    for story in items:
        if not isinstance(story, dict):
            continue
        story_id = _story_id(story)
        if not story_id:
            continue
        existing = await get_item(STORY_APP, story_id)
        if isinstance(existing, dict) and (
            _is_placeholder(existing) or _has_criteria(existing)
        ):
            continue
        item = copy.deepcopy(story)
        item["app"] = STORY_APP
        item["id"] = story_id
        item["acceptance_criteria"] = PLACEHOLDER
        item.setdefault("created_at", now)
        item["updated_at"] = now
        await put_item(item)
        writes += 1
        logger.info("added acceptance criteria placeholder to %s", story_id)
    return writes


async def apply_placeholders(
    stories: list[dict[str, Any]] | None = None,
) -> int:
    """Alias for apply_story_structure returning the actual write counter."""
    return await apply_story_structure(stories)
