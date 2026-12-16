"""Persist Product Owner suggestion snapshots in Clio."""

import logging
from datetime import datetime, timezone

from clio_client import get_item, put_item

SUGGEST_SNAPSHOT_ID = "suggest-next-snapshot"
IN_PROGRESS_SNAPSHOT_ID = "in-progress-snapshot"
STALE_AFTER_MINUTES = 120

logger = logging.getLogger(__name__)


async def save_suggest_snapshot(result: dict) -> dict | None:
    """Save the Product Owner suggestion result as a Clio snapshot."""
    try:
        return await put_item(
            "po",
            SUGGEST_SNAPSHOT_ID,
            **result,
            computed_at=datetime.now(timezone.utc).isoformat(),
            schema_version=1,
        )
    except Exception as exc:
        logger.error("failed to save suggest snapshot: %s", exc)
        return None


async def load_suggest_snapshot() -> dict | None:
    """Load the Product Owner suggestion snapshot from Clio."""
    try:
        return await get_item("po", SUGGEST_SNAPSHOT_ID)
    except Exception as exc:
        logger.error("failed to load suggest snapshot: %s", exc)
        return None


async def save_in_progress_snapshot(items: list[dict]) -> dict | None:
    """Save the in-progress story snapshot in Clio."""
    try:
        return await put_item(
            "po",
            IN_PROGRESS_SNAPSHOT_ID,
            items=items,
            computed_at=datetime.now(timezone.utc).isoformat(),
            schema_version=1,
        )
    except Exception as exc:
        logger.error("failed to save in-progress snapshot: %s", exc)
        return None


async def load_in_progress_snapshot() -> dict | None:
    """Load the in-progress story snapshot from Clio."""
    try:
        return await get_item("po", IN_PROGRESS_SNAPSHOT_ID)
    except Exception as exc:
        logger.error("failed to load in-progress snapshot: %s", exc)
        return None


def is_stale(
    computed_at: str | None, threshold_minutes: int = STALE_AFTER_MINUTES
) -> bool:
    """Return whether a snapshot timestamp is missing, invalid, or too old."""
    if computed_at is None:
        return True
    try:
        parsed = datetime.fromisoformat(computed_at)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - parsed).total_seconds() > (
            threshold_minutes * 60
        )
    except Exception:
        return True


async def refresh_snapshots() -> dict:
    """Recompute and persist the suggestion and in-progress snapshots."""
    from po import get_backlog, suggest_next

    suggest = await suggest_next()
    await save_suggest_snapshot(suggest)

    backlog = await get_backlog()
    in_progress = [
        item for item in backlog if item.get("state") == "In Progress"
    ]
    in_progress.sort(
        key=lambda item: (
            item.get("priority") or 99,
            item.get("identifier") or "",
        )
    )
    for item in in_progress:
        item["agent"] = item.get("finished_by_agent") or item.get("picked_by_agent")
    await save_in_progress_snapshot(in_progress)

    return {
        "computed_at": datetime.now(timezone.utc).isoformat(),
        "count": len(suggest.get("backlog", [])),
    }
