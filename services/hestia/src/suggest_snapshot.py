"""Persist Product Owner suggestion snapshots in Clio."""

import logging
from datetime import datetime, timezone

from clio_client import get_item, put_item

SUGGEST_SNAPSHOT_ID = "suggest-next-snapshot"
IN_PROGRESS_SNAPSHOT_ID = "in-progress-snapshot"
STALE_AFTER_MINUTES = 120
SUGGEST_SNAPSHOT_LIMIT = 20
IN_PROGRESS_DEBOUNCE_SECONDS = 30

_last_in_progress_refresh_at: datetime | None = None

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


async def refresh_in_progress_snapshot() -> dict:
    """Recompute and persist the in-progress story snapshot without an LLM."""
    global _last_in_progress_refresh_at

    now = datetime.now(timezone.utc)
    if (
        _last_in_progress_refresh_at is not None
        and (now - _last_in_progress_refresh_at).total_seconds()
        < IN_PROGRESS_DEBOUNCE_SECONDS
    ):
        logger.info("debouncing in-progress snapshot refresh")
        return {
            "computed_at": _last_in_progress_refresh_at.isoformat(),
            "count": None,
            "debounced": True,
        }

    try:
        from po import get_backlog

        backlog = await get_backlog()
        in_progress = [item for item in backlog if item.get("state") == "In Progress"]
        in_progress.sort(
            key=lambda item: (
                item.get("priority") or 99,
                item.get("identifier") or "",
            )
        )
        for item in in_progress:
            item["agent"] = item.get("finished_by_agent") or item.get("picked_by_agent")
        await save_in_progress_snapshot(in_progress)
        _last_in_progress_refresh_at = now
        return {
            "computed_at": now.isoformat(),
            "count": len(in_progress),
            "debounced": False,
        }
    except Exception as exc:
        logger.error("failed to refresh in-progress snapshot: %s", exc)
        return {
            "computed_at": None,
            "count": None,
            "debounced": False,
            "error": str(exc),
        }


async def refresh_snapshots() -> dict:
    """Recompute and persist the suggestion and in-progress snapshots."""
    from po import suggest_next

    suggest = await suggest_next(limit=SUGGEST_SNAPSHOT_LIMIT)
    await save_suggest_snapshot(suggest)
    await refresh_in_progress_snapshot()

    return {
        "computed_at": datetime.now(timezone.utc).isoformat(),
        "count": len(suggest.get("backlog", [])),
    }
