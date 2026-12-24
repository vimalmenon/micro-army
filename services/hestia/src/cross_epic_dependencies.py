"""Clio-backed cross-epic dependency records (COM-258)."""

import logging
import uuid
from datetime import datetime, timezone

from clio_client import get_item_strict, put_item, query_items
from sophia_models import (
    CrossEpicDependency,
    CrossEpicDependencyCreate,
    CrossEpicDependencyUpdate,
)

logger = logging.getLogger(__name__)

APP_PARTITION = "cross-epic-dependencies"
_VALID_STATUSES = {"open", "in_progress", "blocked", "resolved"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_id() -> str:
    return f"dep-{uuid.uuid4().hex[:12]}"


def _normalize_record(raw: object) -> dict | None:
    """Return a canonical stored record dict, or None when malformed."""
    if not isinstance(raw, dict):
        return None
    record_id = raw.get("id")
    source = raw.get("source_epic") or raw.get("source") or raw.get("from_epic")
    target = raw.get("target_epic") or raw.get("target") or raw.get("to_epic")
    if not record_id or not isinstance(source, str) or not isinstance(target, str):
        return None
    source = source.strip()
    target = target.strip()
    if not source or not target or source == target:
        return None
    status = raw.get("status") if raw.get("status") in _VALID_STATUSES else "open"
    created_at = raw.get("created_at") or _now()
    updated_at = raw.get("updated_at") or created_at
    try:
        record = CrossEpicDependency(
            id=str(record_id),
            source_epic=source,
            target_epic=target,
            source_story=raw.get("source_story") or None,
            target_story=raw.get("target_story") or None,
            description=str(raw.get("description") or ""),
            status=status,
            owner=raw.get("owner") or None,
            created_at=str(created_at),
            updated_at=str(updated_at),
            created_by=raw.get("created_by") or None,
            updated_by=raw.get("updated_by") or None,
        )
    except Exception:  # noqa: BLE001 — skip malformed stored records
        return None
    return record.model_dump()


async def create_cross_epic_dependency(
    payload: CrossEpicDependencyCreate, actor: str = "admin"
) -> dict:
    dependency_id = _new_id()
    now = _now()
    fields = payload.model_dump()
    fields.update(
        created_at=now,
        updated_at=now,
        created_by=actor,
        updated_by=actor,
    )
    await put_item(APP_PARTITION, dependency_id, **fields)
    record = {"id": dependency_id, **fields}
    logger.info(
        "cross-epic dependency created: %s (%s -> %s by %s)",
        dependency_id,
        record["source_epic"],
        record["target_epic"],
        actor,
    )
    return record


async def get_cross_epic_dependency(dependency_id: str) -> dict | None:
    raw = await get_item_strict(APP_PARTITION, dependency_id)
    if raw is None:
        return None
    return _normalize_record(raw)


async def list_cross_epic_dependencies() -> list[dict]:
    items = await query_items(APP_PARTITION, strict=True)
    records = [record for item in items if (record := _normalize_record(item))]
    records.sort(key=lambda item: (item["created_at"], item["id"]), reverse=True)
    return records


async def update_cross_epic_dependency(
    dependency_id: str,
    payload: CrossEpicDependencyUpdate,
    actor: str = "admin",
) -> dict | None:
    current = await get_cross_epic_dependency(dependency_id)
    if current is None:
        return None
    updates = payload.model_dump(exclude_unset=True)
    merged = {**current, **updates}
    source = str(merged.get("source_epic") or "").strip()
    target = str(merged.get("target_epic") or "").strip()
    if not source or not target:
        raise ValueError("source_epic and target_epic must not be empty")
    if source == target:
        raise ValueError("source_epic and target_epic must differ")
    now = _now()
    merged.update(
        source_epic=source,
        target_epic=target,
        updated_at=now,
        updated_by=actor,
    )
    fields = {
        key: merged.get(key)
        for key in (
            "source_epic",
            "target_epic",
            "source_story",
            "target_story",
            "description",
            "status",
            "owner",
            "created_at",
            "updated_at",
            "created_by",
            "updated_by",
        )
    }
    await put_item(APP_PARTITION, dependency_id, **fields)
    record = {"id": dependency_id, **fields}
    logger.info(
        "cross-epic dependency updated: %s (%s -> %s by %s)",
        dependency_id,
        source,
        target,
        actor,
    )
    return record
