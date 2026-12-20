"""Disk hygiene helper for Hermes.

Runs safe, idempotent cache/cleanup tasks and returns the number of bytes freed.
Missing paths are no-ops, a dry run reports candidates without deleting, and
the Hermes route wraps the run in fail-soft error handling.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
from pathlib import Path
from typing import NamedTuple

logger = logging.getLogger(__name__)

DISK_ALERT_THRESHOLD_PERCENT = 80.0
FACTS_PATH = Path.home() / ".hermes" / "tools" / "facts.json"


def _path_size(path: Path) -> int:
    """Return total size in bytes for a file or directory (missing -> 0)."""
    try:
        if path.is_symlink() or path.is_file():
            return path.stat().st_size
        if path.is_dir():
            total = 0
            for root, dirs, files in os.walk(path):
                dirs[:] = [d for d in dirs if not (Path(root) / d).is_symlink()]
                for name in files:
                    candidate = Path(root) / name
                    try:
                        if candidate.is_symlink() or candidate.is_file():
                            total += candidate.stat().st_size
                    except OSError:
                        continue
            return total
    except OSError:
        return 0
    return 0


def _remove_path(path: Path) -> None:
    try:
        if path.is_symlink() or path.is_file():
            path.unlink()
        elif path.is_dir():
            shutil.rmtree(path)
    except FileNotFoundError:
        return
    except Exception:
        logger.warning("Failed to remove %s", path, exc_info=True)


def _prune_directory_contents(
    directory: str | os.PathLike[str] | None,
    *,
    label: str,
    dry_run: bool,
) -> int:
    if directory is None:
        return 0
    try:
        path = Path(directory).expanduser()
        if not path.exists():
            return 0
        candidates = [child for child in path.iterdir() if child.exists()]
        freed = sum(_path_size(child) for child in candidates)
        if not dry_run:
            for child in candidates:
                _remove_path(child)
    except Exception as exc:
        logger.warning("Disk hygiene %s failed: %s", label, exc, exc_info=True)
        return 0
    if dry_run:
        logger.info(
            "Disk hygiene %s dry_run candidate=%s candidates=%d freed_bytes=%d",
            label,
            path,
            len(candidates),
            freed,
        )
        return freed
    logger.info("Disk hygiene %s pruned=%s freed_bytes=%d", label, path, freed)
    return freed


def prune_apt_cache(
    cache_dir: str | os.PathLike[str] = "/var/cache/apt/archives",
    *,
    dry_run: bool = False,
) -> int:
    """Prune apt cache files; missing directory is a no-op."""
    return _prune_directory_contents(cache_dir, label="apt_cache", dry_run=dry_run)


def prune_npm_cache(
    cache_dir: str | os.PathLike[str] | None = None,
    *,
    dry_run: bool = False,
) -> int:
    """Prune the npm cache; missing directory is a no-op."""
    path = (
        Path(cache_dir)
        if cache_dir is not None
        else Path(os.environ.get("npm_config_cache", "~/.npm")).expanduser()
    )
    if path.name == ".npm":
        path = path / "_cacache"
    return _prune_directory_contents(path, label="npm_cache", dry_run=dry_run)


def prune_uv_cache(
    cache_dir: str | os.PathLike[str] | None = None,
    *,
    dry_run: bool = False,
) -> int:
    """Prune the uv cache; missing directory is a no-op."""
    path = (
        Path(cache_dir)
        if cache_dir is not None
        else Path(os.environ.get("UV_CACHE_DIR", "~/.cache/uv")).expanduser()
    )
    return _prune_directory_contents(path, label="uv_cache", dry_run=dry_run)


def prune_backup_zips(
    backup_dir: str | os.PathLike[str] = "~/.hermes/backups",
    *,
    dry_run: bool = False,
) -> int:
    """Prune stale pre-update backup zips; missing directory is a no-op."""
    try:
        path = Path(backup_dir).expanduser()
        if not path.is_dir():
            return 0
        candidates = sorted(
            child
            for child in path.iterdir()
            if child.is_file() and child.suffix.lower() == ".zip"
        )
        freed = sum(_path_size(child) for child in candidates)
        if not dry_run:
            for child in candidates:
                _remove_path(child)
    except Exception as exc:
        logger.warning("Disk hygiene backup_zips failed: %s", exc, exc_info=True)
        return 0
    if dry_run:
        logger.info(
            "Disk hygiene backup_zips dry_run candidate=%s candidates=%d freed_bytes=%d",
            path,
            len(candidates),
            freed,
        )
        return freed
    logger.info("Disk hygiene backup_zips pruned=%s freed_bytes=%d", path, freed)
    return freed


def prune_old_tools(
    tools_dir: str | os.PathLike[str] | None = None,
    *,
    dry_run: bool = False,
    protected: set[str] | None = None,
) -> int:
    """Prune direct children except facts.json and caller-protected names.

    Callers must supply any active tool names that need to be kept.
    """
    try:
        if tools_dir is None:
            tools_dir = Path.home() / ".hermes" / "tools"
        path = Path(tools_dir).expanduser()
        if not path.is_dir():
            return 0
        excluded = {"facts.json"} | (protected or set())
        candidates = [child for child in path.iterdir() if child.name not in excluded]
        freed = sum(_path_size(child) for child in candidates)
        if dry_run:
            logger.info(
                "Disk hygiene old_tools dry_run candidate=%s candidates=%d freed_bytes=%d",
                path,
                len(candidates),
                freed,
            )
            return freed
        for child in candidates:
            _remove_path(child)
        logger.info("Disk hygiene old_tools pruned=%s freed_bytes=%d", path, freed)
        return freed
    except Exception as exc:
        logger.warning("Disk hygiene old_tools failed: %s", exc, exc_info=True)
        return 0


prune_apt = prune_apt_cache
prune_npm = prune_npm_cache
prune_uv = prune_uv_cache
prune_backups = prune_backup_zips
prune_stale_backups = prune_backup_zips
prune_tools = prune_old_tools
prune_hermes_tools = prune_old_tools


TOOLS_METADATA_NAMES = frozenset({"facts.json", ".install.lock"})


def prune_tools_directory(
    tools_dir: str | os.PathLike[str] | None = None,
    facts_path: str | Path | None = None,
    *,
    dry_run: bool = False,
) -> int:
    """Prune ~/.hermes/tools entries not referenced in facts.json, fail-closed.

    Protected active-version entries from facts.json are never deleted. If
    facts.json is missing, unreadable, or malformed the loader's failure flag
    makes this a no-op (returns 0 and deletes nothing). A missing tools
    directory is also a no-op. ``dry_run`` reports candidates and freed bytes
    without deleting anything; freed bytes are logged via ``logger.info``.
    """
    path = (
        Path(tools_dir).expanduser()
        if tools_dir is not None
        else Path.home() / ".hermes" / "tools"
    )
    facts = load_facts_protected_versions(facts_path)
    if facts.failed:
        logger.warning(
            "Disk hygiene tools_directory skipped=%s reason=facts_unavailable",
            path,
        )
        return 0
    if not path.is_dir():
        return 0
    protected = facts.protected
    try:
        entries = sorted(
            child for child in path.iterdir() if child.name not in TOOLS_METADATA_NAMES
        )
    except OSError:
        return 0
    candidates = [child for child in entries if child.name not in protected]
    protected_count = sum(1 for child in entries if child.name in protected)
    freed = sum(_path_size(child) for child in candidates)
    if dry_run:
        logger.info(
            "Disk hygiene tools_directory dry_run candidate=%s candidates=%d "
            "protected=%d freed_bytes=%d",
            path,
            len(candidates),
            protected_count,
            freed,
        )
        return freed
    for child in candidates:
        _remove_path(child)
    logger.info(
        "Disk hygiene tools_directory pruned=%s candidates=%d protected=%d "
        "freed_bytes=%d",
        path,
        len(candidates),
        protected_count,
        freed,
    )
    return freed


prune_tools = prune_tools_directory


def run_disk_hygiene(dry_run: bool = False) -> int:
    """Run disk hygiene and return freed bytes (0 when nothing was pruned)."""
    try:
        freed = (
            prune_apt_cache(dry_run=dry_run)
            + prune_npm_cache(dry_run=dry_run)
            + prune_uv_cache(dry_run=dry_run)
            + prune_backup_zips(dry_run=dry_run)
        )
    except Exception:
        logger.warning("Disk hygiene run failed", exc_info=True)
        return 0
    logger.info("Disk hygiene complete freed_bytes=%d dry_run=%s", freed, dry_run)
    return freed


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


class FactsLoadResult(NamedTuple):
    """Result of loading facts.json: protected entries plus failure flag."""

    protected: set[str]
    failed: bool

    @property
    def ok(self) -> bool:
        return not self.failed


def load_facts_protected_versions(path: str | Path | None = None) -> FactsLoadResult:
    """Load protected active tool-version entries and a fail-closed flag.

    Reads ``~/.hermes/tools/facts.json`` (or ``path`` when supplied) and builds
    the set of referenced active-version ``entry`` directory names under
    ``packages``. Returns ``(protected, failed)``: missing, unreadable, or
    unparseable/malformed facts return an empty protected set with ``failed``
    True so callers must not prune.
    """
    facts_path = FACTS_PATH if path is None else Path(path)
    try:
        raw = facts_path.read_text(encoding="utf-8-sig")
        data = json.loads(raw)
    except (OSError, TypeError, ValueError):
        return FactsLoadResult(protected=set(), failed=True)

    if not isinstance(data, dict):
        return FactsLoadResult(protected=set(), failed=True)
    packages = data.get("packages")
    if not isinstance(packages, dict):
        return FactsLoadResult(protected=set(), failed=True)

    protected: set[str] = set()
    for info in packages.values():
        if not isinstance(info, dict):
            continue
        entry = info.get("entry")
        if isinstance(entry, str) and entry.strip():
            protected.add(entry.strip())
    return FactsLoadResult(protected=protected, failed=False)


load_facts = load_facts_protected_versions
load_facts_with_status = load_facts_protected_versions
load_facts_status = load_facts_protected_versions
read_facts_protected = load_facts_protected_versions
load_protected_active_versions_with_status = load_facts_protected_versions
load_protected_active_versions_with_failure_flag = load_facts_protected_versions
load_protected_versions_with_status = load_facts_protected_versions


def load_protected_active_versions(path: str | Path | None = None) -> set[str]:
    """Return the set of protected active tool-version entries from facts.json.

    Reads ``~/.hermes/tools/facts.json`` (or ``path`` when supplied) and returns
    the ``entry`` directory names recorded for every package under
    ``packages``. These are the active installed versions that disk hygiene must
    never prune. A missing, unreadable, or malformed facts file fails soft and
    returns an empty set instead of raising; callers that prune must use
    ``load_facts_protected_versions`` to observe the failure flag.
    """
    return load_facts_protected_versions(path).protected


def facts_pruning_allowed(path: str | Path | None = None) -> bool:
    """Return True only when facts.json loaded successfully (fail-closed)."""
    return load_facts_protected_versions(path).ok


pruning_allowed = facts_pruning_allowed
get_protected_active_versions = load_protected_active_versions
