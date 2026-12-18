"""Story-structure backfill CLI skeleton and read-only story reader for Clio KV.

Dry-run is the default. Follow-up stories will wire the backfill build_*
helpers and write paths into this module.
"""

import argparse
import asyncio
import logging
import os
from collections.abc import Sequence
from typing import Any, Awaitable, Callable

import httpx

logger = logging.getLogger(__name__)

STORY_APP = "story"
PLACEHOLDER = "Acceptance criteria to be defined."
DRY_RUN_BANNER = "DRY RUN — no changes written"


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser for the backfill."""
    parser = argparse.ArgumentParser(description="Backfill story structure in Clio KV.")
    parser.add_argument(
        "--apply",
        action="store_true",
        default=False,
        help="Write changes to Clio KV (default: dry-run).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the story-structure backfill CLI (dry-run unless --apply is passed)."""
    args = build_parser().parse_args(argv)
    if not args.apply:
        print(DRY_RUN_BANNER)
        counts = asyncio.run(_read_before_counts())
        print(f'Main stories: {counts["main"]}')
        print(f'Orphan stories: {counts["orphans"]}')
    return 0


def _dynamo_svc_url() -> str:
    return (
        os.getenv("DYNAMO_SVC_URL")
        or os.getenv("CLIO_SVC_URL")
        or "http://clio.microservices.svc.cluster.local:8000"
    )


DEFAULT_DYNAMO_SVC_URL = _dynamo_svc_url()


async def get_item(app: str, id_: str) -> dict[str, Any] | None:
    """Get a Clio KV item by app and ID, or return None if absent."""
    async with httpx.AsyncClient() as client:
        resp = await client.get(
            f"{_dynamo_svc_url()}/vimal/item/{app}", params={"id": id_}
        )
    if resp.status_code == 404:
        return None
    if resp.status_code != 200:
        raise RuntimeError(f"clio get item returned {resp.status_code}")
    data = resp.json()
    item = data.get("item") if isinstance(data, dict) else None
    return item if isinstance(item, dict) else None


async def query_items(app: str) -> list[dict[str, Any]]:
    """Query Clio KV for dictionary records in the given app partition."""
    async with httpx.AsyncClient() as client:
        resp = await client.post(
            f"{_dynamo_svc_url()}/vimal/query",
            json={
                "key_condition_expression": "app = :app",
                "expression_attr_values": {":app": app},
            },
        )
    if resp.status_code != 200:
        raise RuntimeError(f"clio query items returned {resp.status_code}")
    data = resp.json()
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, dict)]


def build_story_reader(
    app: str = STORY_APP,
    *,
    get_item_fn: Callable[[str, str], Awaitable[dict[str, Any] | None]] | None = None,
    query_items_fn: Callable[[str], Awaitable[list[dict[str, Any]]]] | None = None,
) -> Callable[[str | None], Awaitable[list[dict[str, Any]]]]:
    """Build a read-only async reader for one story or an app's stories."""

    async def reader(story_id: str | None = None) -> list[dict[str, Any]]:
        """Return matching stories, or log a read failure and return no rows."""
        try:
            getter = get_item_fn or get_item
            querier = query_items_fn or query_items
            if story_id is not None:
                item = await getter(app, story_id)
                return [item] if isinstance(item, dict) else []
            items = await querier(app)
            return [
                item for item in items if isinstance(item, dict) and item.get("app") == app
            ]
        except Exception as exc:
            logger.error("failed to read Clio stories for app %s: %s", app, exc)
            return []

    return reader


def build_before_counts(stories: list[dict[str, Any]]) -> dict[str, int]:
    """Count main and orphan stories before backfill, skipping non-dict entries."""
    main_count = orphan_count = 0
    for story in stories:
        if not isinstance(story, dict):
            continue
        parent = story.get("parent")
        if (
            story.get("wrapper") is True
            or story.get("main_story") is True
            or story.get("id") == "main-story:backfill"
            or story.get("identifier") == "main-story:backfill"
            or (isinstance(parent, str) and parent)
        ):
            main_count += 1
        else:
            orphan_count += 1
    return {"main": main_count, "orphans": orphan_count}


async def _read_before_counts() -> dict[str, int]:
    stories = await build_story_reader()(None)
    return build_before_counts(stories)


if __name__ == "__main__":
    raise SystemExit(main())
