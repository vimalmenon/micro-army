from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import SupportsIndex, SupportsInt

from clio_client import get_item, put_item
from grooming_models import GroomingStatusResponse

logger = logging.getLogger(__name__)

APP_PARTITION = "grooming-status"
STATUS_ID = "latest"
APP = APP_PARTITION
ID = STATUS_ID
GROOMING_STATUS_APP = APP_PARTITION
GROOMING_STATUS_ID = STATUS_ID


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _as_nonneg_int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(
        value, (str, bytes, bytearray, SupportsInt, SupportsIndex)
    ):
        return 0
    try:
        return max(0, int(value))
    except (TypeError, ValueError, OverflowError):
        return 0


def _status_from_record(stored: dict | None) -> GroomingStatusResponse:
    if not isinstance(stored, dict):
        return GroomingStatusResponse()

    def timestamp(key: str) -> str | None:
        value = stored.get(key)
        return value if isinstance(value, str) else None

    last_grooming_run_at = timestamp("last_grooming_run_at")
    last_split_run_at = timestamp("last_split_run_at")
    return GroomingStatusResponse(
        promoted=_as_nonneg_int(stored.get("promoted")),
        flagged=_as_nonneg_int(stored.get("flagged")),
        split=_as_nonneg_int(stored.get("split")),
        last_grooming_run_at=last_grooming_run_at,
        last_split_run_at=last_split_run_at,
        last_run_at=timestamp("last_run_at")
        or max(
            (ts for ts in (last_grooming_run_at, last_split_run_at) if ts),
            default=None,
        ),
        created_at=timestamp("created_at"),
        updated_at=timestamp("updated_at"),
    )


async def build_grooming_status() -> GroomingStatusResponse:
    try:
        stored = await get_item(APP_PARTITION, STATUS_ID)
    except Exception as exc:
        logger.error(
            "failed to read grooming status app=%s id=%s: %s",
            APP_PARTITION,
            STATUS_ID,
            exc,
        )
        return GroomingStatusResponse()
    return _status_from_record(stored)


async def read_grooming_status() -> GroomingStatusResponse:
    return await build_grooming_status()


async def write_grooming_status(
    *,
    promoted: int = 0,
    flagged: int = 0,
    split: int = 0,
    last_grooming_run_at: str | None = None,
    last_split_run_at: str | None = None,
) -> GroomingStatusResponse | None:
    try:
        existing = await get_item(APP_PARTITION, STATUS_ID)
    except Exception as exc:
        logger.error(
            "failed to read existing grooming status app=%s id=%s: %s",
            APP_PARTITION,
            STATUS_ID,
            exc,
        )
        existing = None

    now = _now()
    record = GroomingStatusResponse(
        promoted=promoted,
        flagged=flagged,
        split=split,
        last_grooming_run_at=last_grooming_run_at or now,
        last_split_run_at=last_split_run_at or now,
        last_run_at=now,
        created_at=(
            str(existing.get("created_at") or now)
            if isinstance(existing, dict)
            else now
        ),
        updated_at=now,
    )
    fields = record.model_dump(exclude={"app", "id"})
    try:
        saved = await put_item(APP_PARTITION, STATUS_ID, **fields)
    except Exception as exc:
        logger.error(
            "failed to write grooming status app=%s id=%s: %s",
            APP_PARTITION,
            STATUS_ID,
            exc,
        )
        return None

    logger.info("wrote grooming status app=%s id=%s", APP_PARTITION, STATUS_ID)
    if isinstance(saved, dict):
        return _status_from_record(
            {"app": APP_PARTITION, "id": STATUS_ID, **fields, **saved}
        )
    return record


persist_grooming_status = write_grooming_status
upsert_grooming_status = write_grooming_status
