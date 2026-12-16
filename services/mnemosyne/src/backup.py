"""Create, inspect, and verify SQLite snapshots for Mnemosyne."""

import logging
import os
import shutil
import sqlite3
import sys
import urllib.request
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path

from config import settings

BACKUP_PREFIX = "mnemosyne-"
BACKUP_SUFFIX = ".db"
DEFAULT_KEEP_DAYS = 14
DEFAULT_MAX_AGE_HOURS = 26

logger = logging.getLogger(__name__)


def _as_utc(value: datetime) -> datetime:
    """Interpret naive datetimes as UTC and normalize aware ones to UTC."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _backup_mtimes(backup_dir: str) -> Iterator[tuple[Path, float]]:
    """Yield matching files and their modification times."""
    for path in Path(backup_dir).glob(f"{BACKUP_PREFIX}*{BACKUP_SUFFIX}"):
        try:
            if path.is_file():
                yield path, path.stat().st_mtime
        except FileNotFoundError:
            continue


def build_backup_path(backup_dir: str, now: datetime) -> str:
    """Return the snapshot path for the given date."""
    return os.path.join(backup_dir, f"{BACKUP_PREFIX}{now:%Y%m%d}{BACKUP_SUFFIX}")


def is_backup_stale(
    last_ts: datetime | None,
    max_age_hours: int = DEFAULT_MAX_AGE_HOURS,
    now: datetime | None = None,
) -> bool:
    """Return whether the latest snapshot is missing or past its age limit."""
    if last_ts is None:
        return True
    now = datetime.now(timezone.utc) if now is None else _as_utc(now)
    return now - _as_utc(last_ts) > timedelta(hours=max_age_hours)


def prune_old_backups(
    backup_dir: str, keep_days: int, now: datetime | None = None
) -> int:
    """Delete snapshots older than the retention window and count deletions."""
    now = datetime.now(timezone.utc) if now is None else _as_utc(now)
    cutoff = (now - timedelta(days=keep_days)).timestamp()
    pruned = 0
    for path, mtime in _backup_mtimes(backup_dir):
        if mtime < cutoff:
            try:
                path.unlink()
            except FileNotFoundError:
                continue
            pruned += 1
    return pruned


def latest_backup(backup_dir: str) -> tuple[str, datetime] | None:
    """Return the newest snapshot path and its UTC modification time."""
    newest = max(_backup_mtimes(backup_dir), key=lambda entry: entry[1], default=None)
    if newest is None:
        return None
    path, mtime = newest
    return str(path), datetime.fromtimestamp(mtime, timezone.utc)


def run_backup(
    db_path: str, backup_dir: str, keep_days: int, now: datetime | None = None
) -> str:
    """Take an online SQLite snapshot, then enforce local retention."""
    now = datetime.now(timezone.utc) if now is None else now
    os.makedirs(backup_dir, exist_ok=True)
    dest_path = build_backup_path(backup_dir, now)
    if not Path(db_path).is_file():
        raise FileNotFoundError(f"Source database not found: {db_path}")
    if Path(dest_path).exists() and os.path.samefile(db_path, dest_path):
        raise ValueError("Source database and backup destination are the same file")

    src = sqlite3.connect(db_path)
    try:
        dest = sqlite3.connect(dest_path)
        try:
            src.backup(dest)
        finally:
            dest.close()
    finally:
        src.close()

    logger.info("SQLite backup written to %s", dest_path)
    pruned = prune_old_backups(backup_dir, keep_days, now)
    logger.info("Pruned %d old backups", pruned)
    return dest_path


def off_pvc_copy(backup_path: str) -> bool:
    """Upload a snapshot when enabled, without failing the local backup."""
    try:
        if not settings.off_pvc_enabled:
            logger.info("Off-PVC copy disabled")
            return False
        if not settings.off_pvc_url:
            logger.warning("Off-PVC copy enabled but no URL configured")
            return False

        with open(backup_path, "rb") as backup_file:
            request = urllib.request.Request(
                settings.off_pvc_url,
                data=backup_file.read(),
                headers={"Content-Type": "application/octet-stream"},
                method="POST",
            )
        with urllib.request.urlopen(request, timeout=30):
            return True
    except Exception as exc:
        logger.warning("Off-PVC copy failed (fail-soft): %s", exc)
        return False


def restore_to_scratch(backup_path: str, scratch_path: str) -> dict:
    """Copy a snapshot to scratch and report its integrity and table counts."""
    Path(scratch_path).parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(backup_path, scratch_path)
    conn = sqlite3.connect(scratch_path)
    try:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        counts = {
            "issues": conn.execute("SELECT COUNT(*) FROM issues").fetchone()[0],
            "comments": conn.execute("SELECT COUNT(*) FROM issue_comments").fetchone()[0],
            "history": conn.execute("SELECT COUNT(*) FROM issue_history").fetchone()[0],
            "labels": conn.execute("SELECT COUNT(*) FROM issue_labels").fetchone()[0],
        }
    finally:
        conn.close()
    return {"scratch_path": scratch_path, "integrity": integrity, "counts": counts}


def get_backup_status(
    backup_dir: str,
    max_age_hours: int = DEFAULT_MAX_AGE_HOURS,
    now: datetime | None = None,
) -> dict:
    """Report the latest snapshot, its age, and the number available."""
    now = datetime.now(timezone.utc) if now is None else _as_utc(now)
    newest = latest_backup(backup_dir)
    last_backup, last_ts = newest if newest is not None else (None, None)
    age_hours = (
        round((now - last_ts).total_seconds() / 3600, 2)
        if last_ts is not None
        else None
    )
    return {
        "backup_dir": backup_dir,
        "last_backup": last_backup,
        "last_backup_age_hours": age_hours,
        "stale": is_backup_stale(last_ts, max_age_hours, now),
        "max_age_hours": max_age_hours,
        "backups_available": sum(1 for _ in _backup_mtimes(backup_dir)),
    }


def main() -> int:
    """Run the configured backup and return its CLI exit code."""
    try:
        path = run_backup(settings.db_path, settings.backup_dir, settings.backup_keep_days)
        off_pvc_copy(path)
        print(path)
        return 0
    except Exception as exc:
        logger.error("Backup failed: %s", exc)
        return 1


def main_restore_check() -> int:
    """Restore the newest snapshot to scratch and verify it."""
    try:
        newest = latest_backup(settings.backup_dir)
        if newest is None:
            logger.error("No backups found in %s", settings.backup_dir)
            return 1

        scratch_path = os.path.join(
            settings.backup_dir, "restore-check", "mnemosyne-restored.db"
        )
        result = restore_to_scratch(newest[0], scratch_path)
        if result["integrity"] == "ok" and result["counts"]["issues"] >= 0:
            logger.info("Restore check passed: %s", result)
            return 0
        logger.error("Restore check failed: %s", result)
        return 1
    except Exception as exc:
        logger.error("Restore check failed: %s", exc)
        return 1


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    command = sys.argv[1] if len(sys.argv) > 1 else "backup"
    if command == "backup":
        raise SystemExit(main())
    if command == "restore-check":
        raise SystemExit(main_restore_check())
    print("Usage: python -m backup [backup|restore-check]")
    raise SystemExit(2)
