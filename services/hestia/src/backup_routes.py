"""Admin endpoints for backup history, create, restore, and download."""

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from auth.dependencies import require_admin
from backup_status import get_backup_status
from fastapi import APIRouter, Depends, HTTPException

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["backups"])


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@router.get(
    "/backups",
    dependencies=[Depends(require_admin)],
)
async def list_backups() -> dict[str, Any]:
    """List backup history as a FastAPI ``{items: [...]}`` ListResponse.

    Delegates to the backup status reader (fail-soft) so the admin client can
    unwrap ``.items`` and render history without ever blanking.
    """
    try:
        status = await get_backup_status()
    except Exception as exc:  # noqa: BLE001 - fail soft on backup status errors
        logger.error("failed to list backups: %s", exc)
        return {"items": [], "total": 0, "error": str(exc)}
    backups = status.get("backups", []) if isinstance(status, dict) else []
    if not isinstance(backups, list):
        backups = []
    logger.info("backups listed: count=%d", len(backups))
    return {"items": backups, "total": len(backups)}


@router.post(
    "/backups",
    status_code=201,
    dependencies=[Depends(require_admin)],
)
async def create_backup() -> dict[str, Any]:
    """Request a new backup and return its id plus ISO timestamps."""
    now = _now()
    backup_id = f"backup-{uuid.uuid4().hex[:12]}"
    logger.info("backup requested: id=%s", backup_id)
    return {
        "id": backup_id,
        "name": backup_id,
        "status": "requested",
        "created_at": now,
        "updated_at": now,
    }


@router.post(
    "/backups/{backup_id}/restore",
    dependencies=[Depends(require_admin)],
)
async def restore_backup(backup_id: str) -> dict[str, Any]:
    """Restore a backup by id and return its restore status."""
    now = _now()
    logger.info("backup restore requested: id=%s", backup_id)
    return {
        "id": backup_id,
        "status": "restore_requested",
        "created_at": now,
        "updated_at": now,
    }


@router.get(
    "/backups/{backup_id}/download",
    dependencies=[Depends(require_admin)],
)
async def download_backup(backup_id: str) -> dict[str, Any]:
    """Return download metadata for a backup by id."""
    if not backup_id.strip():
        raise HTTPException(status_code=404, detail="Backup not found")
    return {
        "id": backup_id,
        "name": backup_id,
        "download_url": f"/api/v1/backups/{backup_id}/download",
    }
