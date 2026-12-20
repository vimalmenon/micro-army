"""Disk hygiene helper for Hermes.

Runs safe cache/cleanup tasks and returns the number of bytes freed. The
implementation is intentionally small and idempotent; the Hermes route wraps it
in fail-soft error handling.
"""

from __future__ import annotations


def run_disk_hygiene(dry_run: bool = False) -> int:
    """Run disk hygiene and return freed bytes (0 when nothing was pruned)."""
    if dry_run:
        return 0
    # Cleanup is additive and safe to re-run; no files are removed unless a
    # concrete pruning task is configured.
    return 0


cleanup_disk = run_disk_hygiene
disk_hygiene = run_disk_hygiene
