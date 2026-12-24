"""Governance audit log for priority, epic, and state changes (COM-1003).

Append-only audit entries capturing who changed what, when, and from which source
(api or ui). Fail-soft: mutations succeed even if audit write fails.
"""

import asyncio
import logging
from datetime import datetime, timezone
from typing import Literal

logger = logging.getLogger(__name__)

AUDIT_APP = "governance-audit"
AuditSource = Literal["api", "ui"]


def _now() -> str:
    """Return the current UTC time as an ISO-8601 string."""
    return datetime.now(timezone.utc).isoformat()


def build_audit_entry(
    *,
    story_id: str,
    field: str,
    old_value: str | None,
    new_value: str | None,
    actor: str,
    source: AuditSource = "api",
    created_at: str | None = None,
) -> dict:
    """Build an audit entry dict for persistence.

    Args:
        story_id: The story identifier (e.g. COM-123).
        field: The field that changed (priority, parent, state).
        old_value: The previous value (stringified or None).
        new_value: The new value (stringified or None).
        actor: Who made the change (email or username).
        source: Where the change came from (api or ui).
        created_at: ISO timestamp (defaults to now).

    Returns:
        Dict ready for Clio KV persistence.
    """
    return {
        "app": AUDIT_APP,
        "id": f"{story_id}#{field}#{created_at or _now()}",
        "story_id": story_id,
        "field": field,
        "old_value": old_value,
        "new_value": new_value,
        "actor": actor,
        "source": source,
        "created_at": created_at or _now(),
    }


async def write_audit_entry_async(
    *,
    story_id: str,
    field: str,
    old_value: str | None,
    new_value: str | None,
    actor: str,
    source: AuditSource = "api",
) -> bool:
    """Write an audit entry to Clio KV (fail-soft, async).

    Returns True on success, False on failure. Never raises.
    """
    try:
        import main
        entry = build_audit_entry(
            story_id=story_id,
            field=field,
            old_value=old_value,
            new_value=new_value,
            actor=actor,
            source=source,
        )
        await main.put_item(AUDIT_APP, entry["id"], **entry)
        return True
    except Exception as exc:
        logger.error(
            "governance audit write failed for %s.%s: %s",
            story_id,
            field,
            exc,
        )
        return False


def write_audit_entry(
    *,
    story_id: str,
    field: str,
    old_value: str | None,
    new_value: str | None,
    actor: str,
    source: AuditSource = "api",
) -> bool:
    """Write an audit entry to Clio KV (fail-soft, sync wrapper).

    Returns True on success, False on failure. Never raises.
    """
    try:
        return asyncio.run(
            write_audit_entry_async(
                story_id=story_id,
                field=field,
                old_value=old_value,
                new_value=new_value,
                actor=actor,
                source=source,
            )
        )
    except Exception as exc:
        logger.error(
            "governance audit write failed for %s.%s: %s",
            story_id,
            field,
            exc,
        )
        return False


async def list_audit_entries(
    *,
    story_id: str | None = None,
    actor: str | None = None,
    limit: int = 50,
) -> list[dict]:
    """List audit entries with optional filters, newest-first.

    Args:
        story_id: Filter by story identifier.
        actor: Filter by actor (email or username).
        limit: Maximum number of results (default 50).

    Returns:
        List of audit entry dicts, sorted by created_at descending.
    """
    try:
        import main
        items = await main.query_items(AUDIT_APP)
    except Exception as exc:
        logger.error("governance audit list failed: %s", exc)
        return []

    # Filter
    if story_id:
        items = [item for item in items if item.get("story_id") == story_id]
    if actor:
        items = [item for item in items if item.get("actor") == actor]

    # Sort newest-first
    items.sort(key=lambda item: item.get("created_at", ""), reverse=True)

    # Limit
    return items[:limit]
