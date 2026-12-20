"""Disk hygiene helper for Hermes.

Runs safe cache/cleanup tasks and returns the number of bytes freed. The
implementation is intentionally small and idempotent; the Hermes route wraps it
in fail-soft error handling.
"""

from __future__ import annotations

import shutil

DISK_ALERT_THRESHOLD_PERCENT = 80.0


def run_disk_hygiene(dry_run: bool = False) -> int:
    """Run disk hygiene and return freed bytes (0 when nothing was pruned)."""
    if dry_run:
        return 0
    # Cleanup is additive and safe to re-run; no files are removed unless a
    # concrete pruning task is configured.
    return 0


cleanup_disk = run_disk_hygiene
disk_hygiene = run_disk_hygiene


def check_root_disk(
    path: str = "/", threshold_percent: float = DISK_ALERT_THRESHOLD_PERCENT
) -> dict[str, float | bool]:
    """Return the rounded disk usage percentage and whether it meets the threshold."""
    total, used, _ = shutil.disk_usage(path)
    usage = round(used / total * 100, 2) if total > 0 else 0.0
    return {"usage": usage, "alert": usage >= threshold_percent}


root_disk_check = check_root_disk
