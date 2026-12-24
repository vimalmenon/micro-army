"""Store backlog baselines and report governance changes against them."""

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from pydantic import BaseModel

from clio_client import get_item, put_item
from po import get_backlog

logger = logging.getLogger(__name__)

GOVERNANCE_SNAPSHOT_APP = "governance-snapshot"
SNAPSHOT_ID = "latest"


class SnapshotStory(BaseModel):
    identifier: str
    priority: int | None = None
    parent: str | None = None
    state: str | None = None
    labels: list[str] = []


class GovernanceSnapshot(BaseModel):
    id: str
    created_at: str
    stories: list[SnapshotStory]


class DriftItem(BaseModel):
    kind: Literal["added", "removed", "changed"]
    story_id: str
    field: str | None = None
    old_value: Any = None
    new_value: Any = None
    timestamp: str
    audit_ref: str | None = None


class DriftReport(BaseModel):
    snapshot_id: str
    snapshot_created_at: str
    items: list[DriftItem]


class DriftResponse(BaseModel):
    has_snapshot: bool
    snapshot_id: str | None = None
    snapshot_created_at: str | None = None
    items: list[DriftItem] = []


def _parse_timestamp(value: str) -> datetime:
    timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return timestamp if timestamp.tzinfo else timestamp.replace(tzinfo=timezone.utc)


def _latest_audit_event(
    story_id: str, now: datetime, audit_events: list[dict]
) -> dict | None:
    mention = re.compile(rf"(?<![\w-]){re.escape(story_id)}(?![\w-])")
    latest = None
    latest_at = None
    for event in audit_events:
        scope = event.get("in_scope") or {}
        entries = [
            event.get("request_id"),
            *(scope.get("added") or []),
            *(scope.get("removed") or []),
        ]
        if not any(
            isinstance(entry, str) and mention.search(entry) for entry in entries
        ):
            continue
        changed_at = event.get("changed_at")
        if not isinstance(changed_at, str):
            continue
        try:
            event_at = _parse_timestamp(changed_at)
        except ValueError:
            logger.warning("invalid governance audit timestamp for %s", event.get("id"))
            continue
        if abs(now - event_at) <= timedelta(hours=24) and (
            latest_at is None or event_at > latest_at
        ):
            latest, latest_at = event, event_at
    return latest


def build_drift_report(
    snapshot_stories: list[SnapshotStory],
    current_stories: list[dict],
    audit_events: list[dict],
    *,
    snapshot_created_at: str | None = None,
) -> list[DriftItem]:
    """Compare backlog fields, dating observed changes by recent matching audits."""
    now = datetime.now(timezone.utc)
    observed_at = now.isoformat()
    current = {story["identifier"]: story for story in current_stories}
    items = []
    for story in snapshot_stories:
        story_id = story.identifier
        live = current.pop(story_id, None)
        if live is None:
            items.append(
                DriftItem(
                    kind="removed",
                    story_id=story_id,
                    timestamp=snapshot_created_at or observed_at,
                )
            )
            continue
        changes = []
        for field in ("priority", "parent", "state", "labels"):
            old_value = getattr(story, field)
            new_value = live.get(field, [] if field == "labels" else None)
            if old_value != new_value:
                changes.append((field, old_value, new_value))
        if changes:
            event = _latest_audit_event(story_id, now, audit_events)
            items.extend(
                DriftItem(
                    kind="changed",
                    story_id=story_id,
                    field=field,
                    old_value=old_value,
                    new_value=new_value,
                    timestamp=event["changed_at"] if event else observed_at,
                    audit_ref=event.get("id") if event else None,
                )
                for field, old_value, new_value in changes
            )
    items.extend(
        DriftItem(kind="added", story_id=story_id, timestamp=observed_at)
        for story_id in current
    )
    return sorted(
        items, key=lambda item: _parse_timestamp(item.timestamp), reverse=True
    )


async def take_snapshot() -> GovernanceSnapshot:
    stories = [
        SnapshotStory.model_validate(item) for item in await get_backlog(compact=True)
    ]
    created_at = datetime.now(timezone.utc).isoformat()
    await put_item(
        GOVERNANCE_SNAPSHOT_APP,
        SNAPSHOT_ID,
        created_at=created_at,
        stories=[story.model_dump() for story in stories],
    )
    return GovernanceSnapshot(id=SNAPSHOT_ID, created_at=created_at, stories=stories)


async def load_snapshot() -> GovernanceSnapshot | None:
    item = await get_item(GOVERNANCE_SNAPSHOT_APP, SNAPSHOT_ID)
    if item is None:
        return None
    try:
        snapshot = GovernanceSnapshot.model_validate(item)
        _parse_timestamp(snapshot.created_at)
    except ValueError:
        logger.warning("malformed governance snapshot: %s", SNAPSHOT_ID)
        return None
    return snapshot
