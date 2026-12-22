"""Deterministic file-level coverage inventory and store for the Code Analyst sweep."""

import hashlib
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

from clio_client import put_item, query_items
from config import settings

CODE_COVERAGE_APP = "code-coverage"
REPO_SCOPES = (("micro-army", "services"), ("web", "apps/admin"))
ELIGIBLE_SUFFIXES = (".py", ".ts", ".tsx")
EXCLUDED_DIRS = frozenset(
    {"node_modules", "__pycache__", "dist", "build", ".venv", ".next"}
)

STATE_UNKNOWN = "unknown"
STATE_ANALYSED = "analysed"
STATE_STALE = "stale"
STATE_REMOVED = "removed"

logger = logging.getLogger(__name__)


def _analysis_fields(row: dict) -> dict:
    findings_count = row.get("findings_count")
    return {
        "analysed_sha": row.get("analysed_sha") or None,
        "last_analysed_at": row.get("last_analysed_at") or None,
        "findings_count": 0 if findings_count is None else findings_count,
    }


def _warn_walk_error(error: OSError) -> None:
    logger.warning("code_coverage: could not walk scope: %s", error)


async def sync_inventory() -> list[dict]:
    """Upsert active file units and mark vanished units in searched scopes removed."""
    cache_dir = settings.code_analysis_cache_dir
    root = Path(cache_dir) if cache_dir else None
    if root is None or not root.is_dir():
        logger.warning("code_coverage: cache directory unavailable: %r", cache_dir)
        return []

    scopes: dict[str, Path] = {}
    for repo, path in REPO_SCOPES:
        relative = Path(repo, path)
        scope = root / relative
        if scope.is_dir() and not any(
            (root / part).is_symlink() for part in (relative, *relative.parents[:-1])
        ):
            scopes[repo] = scope
    if not scopes:
        return []

    existing: dict[str, dict] = {}
    for row in await query_items(CODE_COVERAGE_APP):
        if isinstance(row, dict):
            unit_id = row.get("unit_id") or row.get("id")
            if isinstance(unit_id, str) and unit_id:
                existing[unit_id] = row

    updated_at = datetime.now(timezone.utc).isoformat()
    active: dict[str, dict] = {}
    for repo, scope in scopes.items():
        for directory, dirnames, filenames in os.walk(
            scope, onerror=_warn_walk_error, followlinks=False
        ):
            dirnames[:] = sorted(name for name in dirnames if name not in EXCLUDED_DIRS)
            for name in sorted(filenames):
                if not name.endswith(ELIGIBLE_SUFFIXES):
                    continue
                file = Path(directory) / name
                try:
                    sha = hashlib.sha256(file.read_bytes()).hexdigest()
                except OSError as error:
                    logger.warning("code_coverage: could not read %s: %s", file, error)
                    continue

                path = file.relative_to(root / repo).as_posix()
                unit_id = f"{repo}:{path}"
                analysis = _analysis_fields(existing.get(unit_id, {}))
                analysed_sha = analysis["analysed_sha"]
                state = STATE_UNKNOWN
                if analysed_sha:
                    state = STATE_ANALYSED if analysed_sha == sha else STATE_STALE
                active[unit_id] = {
                    "unit_id": unit_id,
                    "repo": repo,
                    "path": path,
                    "sha": sha,
                    "state": state,
                    **analysis,
                    "updated_at": updated_at,
                }

    rows = [active[unit_id] for unit_id in sorted(active)]
    for row in rows:
        await put_item(CODE_COVERAGE_APP, row["unit_id"], **row)

    removed = 0
    for unit_id in sorted(existing.keys() - active.keys()):
        prior = existing[unit_id]
        repo_prefix, _, path_suffix = unit_id.partition(":")
        repo = prior.get("repo") or repo_prefix
        if repo not in scopes or prior.get("state") == STATE_REMOVED:
            continue
        row = {
            "unit_id": unit_id,
            "repo": repo,
            "path": prior.get("path") or path_suffix,
            "sha": prior.get("sha") or "",
            "state": STATE_REMOVED,
            **_analysis_fields(prior),
            "updated_at": updated_at,
        }
        await put_item(CODE_COVERAGE_APP, unit_id, **row)
        removed += 1

    logger.info("code_coverage: synced %d units (%d removed)", len(rows), removed)
    return rows


async def compute_coverage() -> dict:
    """Summarize active file states and report the latest stored sweep timestamp."""
    analysed = stale = unknown = 0
    latest: datetime | None = None
    last_sweep_at: str | None = None
    for row in await query_items(CODE_COVERAGE_APP):
        if not isinstance(row, dict):
            continue
        state = row.get("state")
        if state == STATE_ANALYSED:
            analysed += 1
        elif state == STATE_STALE:
            stale += 1
        elif state != STATE_REMOVED:
            unknown += 1

        value = row.get("updated_at")
        if not isinstance(value, str):
            continue
        try:
            timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            continue
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=timezone.utc)
        if latest is None or timestamp > latest:
            latest = timestamp
            last_sweep_at = value

    total_units = analysed + stale + unknown

    def pct(count: int) -> float:
        return round(count * 100.0 / total_units, 2) if total_units else 0.0

    return {
        "total_units": total_units,
        "analysed": analysed,
        "stale": stale,
        "unknown": unknown,
        "pct_analysed": pct(analysed),
        "pct_stale": pct(stale),
        "pct_unknown": pct(unknown),
        "last_sweep_at": last_sweep_at,
    }
