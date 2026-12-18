"""Backfill story structure in Clio KV with dry-run and apply modes.

Scans story records (app="story"), reports stories missing acceptance
criteria and unparented (orphan) stories, and with --apply writes an
acceptance-criteria placeholder to main stories and groups orphans under
a main-story wrapper. Dry-run is the default and makes zero writes.
"""

import argparse
import asyncio
import copy
import logging
import os
from datetime import datetime, timezone
from typing import Any

import httpx

logger = logging.getLogger(__name__)

STORY_APP = "story"
WRAPPER_ID = "main-story:backfill"
PLACEHOLDER = "Acceptance criteria to be defined."
CLIO_URL = os.getenv("CLIO_SVC_URL", "http://clio:8000")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _story_id(story: dict[str, Any]) -> str:
    return str(story.get("identifier") or story.get("id") or "")


def _is_wrapper(story: dict[str, Any]) -> bool:
    return bool(story.get("main_story")) or _story_id(story) == WRAPPER_ID


def _has_criteria(story: dict[str, Any]) -> bool:
    value = story.get("acceptance_criteria")
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple)):
        return any(str(item).strip() for item in value)
    return False


async def fetch_stories() -> list[dict[str, Any]]:
    """Scan Clio for story records."""
    url = f"{CLIO_URL.rstrip('/')}/vimal/scan"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(
            url,
            json={
                "filter_expression": "#app = :app_val",
                "expression_attr_names": {"#app": "app"},
                "expression_attr_values": {":app_val": STORY_APP},
                "limit": 200,
            },
        )
    if resp.status_code != 200:
        raise RuntimeError(f"clio scan returned {resp.status_code}")
    data = resp.json()
    items = data.get("items") if isinstance(data, dict) else None
    return [item for item in (items or []) if isinstance(item, dict)]


async def put_item(item: dict[str, Any]) -> dict[str, Any]:
    """Write one item to Clio KV."""
    url = f"{CLIO_URL.rstrip('/')}/vimal/item"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(url, json=item)
    if resp.status_code != 200:
        raise RuntimeError(f"clio put item returned {resp.status_code}")
    data = resp.json()
    return data.get("item", item) if isinstance(data, dict) else item


def _find_missing_criteria(stories: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        story
        for story in stories
        if not _is_wrapper(story) and not _has_criteria(story)
    ]


def _find_orphans(stories: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        story
        for story in stories
        if not _is_wrapper(story)
        and not str(story.get("parent") or "").strip()
        and _story_id(story)
    ]


def _existing_wrapper(stories: list[dict[str, Any]]) -> dict[str, Any] | None:
    for story in stories:
        if _is_wrapper(story):
            return story
    return None


async def run_backfill(*, apply: bool = False) -> dict[str, int]:
    """Run the story-structure backfill; dry-run unless apply=True."""
    stories = await fetch_stories()
    missing = _find_missing_criteria(stories)
    orphans = _find_orphans(stories)
    print(f"Missing acceptance criteria: {len(missing)}")
    print(f"Unparented stories: {len(orphans)}")
    summary = {
        "missing_criteria": len(missing),
        "orphans": len(orphans),
        "placeholders": 0,
        "wrappers": 0,
        "linked_orphans": 0,
        "writes": 0,
    }
    if not apply:
        return summary

    now = _now()
    for story in missing:
        item = copy.deepcopy(story)
        item.setdefault("app", STORY_APP)
        item.setdefault("id", _story_id(story))
        item["acceptance_criteria"] = PLACEHOLDER
        item.setdefault("created_at", now)
        item["updated_at"] = now
        await put_item(item)
        summary["placeholders"] += 1
        summary["writes"] += 1
        logger.info("added acceptance criteria placeholder to %s", _story_id(story))

    wrapper = _existing_wrapper(stories)
    wrapper_id = _story_id(wrapper) if wrapper else ""
    if not wrapper and orphans:
        wrapper_id = WRAPPER_ID
        wrapper_item = {
            "app": STORY_APP,
            "id": wrapper_id,
            "identifier": wrapper_id,
            "title": "Main story wrapper",
            "main_story": True,
            "acceptance_criteria": PLACEHOLDER,
            "created_at": now,
            "updated_at": now,
        }
        await put_item(wrapper_item)
        summary["wrappers"] += 1
        summary["writes"] += 1
        logger.info("created main-story wrapper %s", wrapper_id)

    if wrapper_id:
        for story in orphans:
            item = copy.deepcopy(story)
            item.setdefault("app", STORY_APP)
            item.setdefault("id", _story_id(story))
            item["parent"] = wrapper_id
            item["updated_at"] = now
            await put_item(item)
            summary["linked_orphans"] += 1
            summary["writes"] += 1
            logger.info("linked orphan %s to wrapper %s", _story_id(story), wrapper_id)

    print(
        f"Wrote {summary['writes']} items: {summary['placeholders']} placeholders, "
        f"{summary['wrappers']} wrappers, {summary['linked_orphans']} linked orphans"
    )
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Backfill story structure in Clio KV")
    parser.add_argument(
        "--apply", action="store_true", help="write changes (default: dry-run)"
    )
    args = parser.parse_args()
    asyncio.run(run_backfill(apply=args.apply))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
