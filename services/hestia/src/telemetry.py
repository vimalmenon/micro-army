"""Fail-soft PWA telemetry storage and aggregation."""

import asyncio
import logging
from datetime import datetime, timezone

from clio_client import get_item, put_item

logger = logging.getLogger(__name__)
_lock = asyncio.Lock()


def _coerce_counts(raw: dict) -> dict:
    counts = {}
    for key, value in raw.items():
        try:
            counts[key] = int(value)
        except (TypeError, ValueError):
            counts[key] = 0
    return counts


async def record_event(event: str, meta: dict | None = None) -> dict:
    """Record one telemetry event without allowing telemetry failures to escape."""
    event = (event or "").strip()
    if not event:
        return {"event": "", "count": 0}

    try:
        async with _lock:
            item = await get_item("telemetry", "counts")
            counts = item.get("counts", {}) if item else {}
            last_meta = item.get("last_meta", {}) if item else {}

            if not isinstance(counts, dict):
                counts = {}
            counts = _coerce_counts(counts)
            if not isinstance(last_meta, dict):
                last_meta = {}

            counts[event] = counts.get(event, 0) + 1
            if meta is not None:
                last_meta[event] = meta

            now = datetime.now(timezone.utc).isoformat()
            await put_item(
                "telemetry",
                "counts",
                counts=counts,
                last_meta=last_meta,
                last_event_at=now,
            )
            return {"event": event, "count": counts[event]}
    except Exception:
        logger.warning("Failed to record telemetry event %r", event, exc_info=True)
        return {"event": event, "count": 0}


async def get_telemetry() -> dict:
    """Return aggregated telemetry counts without raising on storage failures."""
    try:
        item = await get_item("telemetry", "counts")
        if item is None:
            return {"counts": {}, "last_event_at": None, "total": 0}

        counts = item.get("counts", {})
        if not isinstance(counts, dict):
            counts = {}
        counts = _coerce_counts(counts)

        return {
            "counts": counts,
            "last_event_at": item.get("last_event_at"),
            "total": sum(counts.values()),
        }
    except Exception:
        logger.warning("Failed to read telemetry", exc_info=True)
        return {"counts": {}, "last_event_at": None, "total": 0}
