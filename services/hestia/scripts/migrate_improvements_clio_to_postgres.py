#!/usr/bin/env python3
"""Migrate improvement records from Clio KV to the Postgres ``improvements`` table (COM-37).

Source: Clio app partition ``improvements`` (DynamoDB-backed KV store).
Target: ``improvements`` table created by :mod:`improvements_pg` (COM-35/COM-36).

The CLI defaults to dry-run: it reads Clio, validates every record, compares
with the current Postgres rows, and reports what would be created/updated
without writing anything. ``--apply`` snapshots the pre-migration Postgres rows
to a backup file, then upserts all improvements in a single transaction (so a
validation or write failure leaves no partial writes). ``--rollback`` restores
the Postgres table to the state captured in that backup file.

Usage::

    cd services/hestia
    PYTHONPATH=src:../.. python3 scripts/migrate_improvements_clio_to_postgres.py
    PYTHONPATH=src:../.. python3 scripts/migrate_improvements_clio_to_postgres.py --apply
    PYTHONPATH=src:../.. python3 scripts/migrate_improvements_clio_to_postgres.py --rollback --backup-file improvements-backup.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

HESTIA_PATH = Path(__file__).resolve().parents[1]
REPO_ROOT = HESTIA_PATH.parents[1]
sys.path[:0] = [str(HESTIA_PATH / "src"), str(REPO_ROOT)]

from clio_client import query_items
from improvement_models import Improvement, Priority, Scope, Status
from improvements_pg import SCHEMA as IMPROVEMENTS_SCHEMA

logger = logging.getLogger(__name__)

IMPROVEMENTS_APP = "improvements"
DEFAULT_BACKUP_FILE = "improvements-clio-migration-backup.json"
BACKUP_FORMAT = "hestia-improvements-clio-migration-backup/v1"

IMPROVEMENT_COLUMNS = (
    "id",
    "title",
    "description",
    "acceptance_criteria",
    "priority",
    "category",
    "scope",
    "evidence",
    "proposer",
    "status",
    "story_id",
    "epic_id",
    "created_at",
    "updated_at",
)

SELECT_IMPROVEMENTS_SQL = (
    "SELECT id, title, description, acceptance_criteria, priority, category, "
    "scope, evidence, proposer, status, story_id, epic_id, created_at, updated_at "
    "FROM improvements ORDER BY created_at"
)

UPSERT_IMPROVEMENT_SQL = """
INSERT INTO improvements (
    id, title, description, acceptance_criteria, priority, category,
    scope, evidence, proposer, status, story_id, epic_id, created_at, updated_at
) VALUES (
    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
)
ON CONFLICT (id) DO UPDATE SET
    title = EXCLUDED.title,
    description = EXCLUDED.description,
    acceptance_criteria = EXCLUDED.acceptance_criteria,
    priority = EXCLUDED.priority,
    category = EXCLUDED.category,
    scope = EXCLUDED.scope,
    evidence = EXCLUDED.evidence,
    proposer = EXCLUDED.proposer,
    status = EXCLUDED.status,
    story_id = EXCLUDED.story_id,
    epic_id = EXCLUDED.epic_id,
    updated_at = EXCLUDED.updated_at
"""

RESTORE_IMPROVEMENT_SQL = """
INSERT INTO improvements (
    id, title, description, acceptance_criteria, priority, category,
    scope, evidence, proposer, status, story_id, epic_id, created_at, updated_at
) VALUES (
    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
)
ON CONFLICT (id) DO UPDATE SET
    title = EXCLUDED.title,
    description = EXCLUDED.description,
    acceptance_criteria = EXCLUDED.acceptance_criteria,
    priority = EXCLUDED.priority,
    category = EXCLUDED.category,
    scope = EXCLUDED.scope,
    evidence = EXCLUDED.evidence,
    proposer = EXCLUDED.proposer,
    status = EXCLUDED.status,
    story_id = EXCLUDED.story_id,
    epic_id = EXCLUDED.epic_id,
    created_at = EXCLUDED.created_at,
    updated_at = EXCLUDED.updated_at
"""


class ImprovementMigrationError(RuntimeError):
    """Raised when the improvement migration cannot run or complete."""


class ImprovementValidationError(ImprovementMigrationError):
    """Raised when source/target data fails integrity validation."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _jsonable(value: Any) -> Any:
    """Convert DB driver values into JSON-serializable backup values."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    return str(value)


def _row_to_dict(row: Any) -> dict[str, Any]:
    if isinstance(row, dict):
        return {column: _jsonable(row.get(column)) for column in IMPROVEMENT_COLUMNS}
    return {
        column: _jsonable(row[index]) if index < len(row) else None
        for index, column in enumerate(IMPROVEMENT_COLUMNS)
    }


def _fetch_pg_rows(conn: Any) -> list[dict[str, Any]]:
    result = conn.execute(SELECT_IMPROVEMENTS_SQL)
    rows = result.fetchall()
    return [_row_to_dict(row) for row in rows or []]


def _improvement_from_clio_item(item: Any) -> Improvement | None:
    """Convert a Clio item into a validated Improvement record."""
    if not isinstance(item, dict):
        return None
    improvement_id = item.get("id")
    if not improvement_id:
        return None

    # Validate required fields
    required = ["title", "description", "acceptance_criteria", "priority", "category", "scope", "evidence", "proposer"]
    for field in required:
        if not item.get(field):
            logger.warning("improvement %s missing required field %s", improvement_id, field)
            return None

    # Parse enums
    try:
        priority = Priority(item["priority"])
        scope = Scope(item["scope"])
        status = Status(item.get("status", "proposed"))
    except (ValueError, KeyError) as exc:
        logger.warning("improvement %s has invalid enum: %s", improvement_id, exc)
        return None

    # Validate timestamps
    created_at = item.get("created_at")
    updated_at = item.get("updated_at")
    if not created_at or not updated_at:
        logger.warning("improvement %s missing timestamps", improvement_id)
        return None

    try:
        return Improvement(
            id=improvement_id,
            title=item["title"],
            description=item["description"],
            acceptance_criteria=item["acceptance_criteria"],
            priority=priority,
            category=item["category"],
            scope=scope,
            evidence=item["evidence"],
            proposer=item["proposer"],
            status=status,
            story_id=item.get("story_id"),
            epic_id=item.get("epic_id"),
            created_at=created_at,
            updated_at=updated_at,
        )
    except Exception as exc:
        logger.warning("improvement %s validation failed: %s", improvement_id, exc)
        return None


def _normalize_clio_items(
    items: Iterable[Any],
) -> tuple[list[Improvement], dict[str, Any]]:
    """Convert Clio items into validated, deduplicated improvement records."""
    by_id: dict[str, Improvement] = {}
    errors: list[str] = []
    duplicates = 0
    invalid = 0
    total = 0

    for item in items or []:
        total += 1
        improvement = _improvement_from_clio_item(item)
        if improvement is None:
            invalid += 1
            continue
        if improvement.id in by_id:
            duplicates += 1
        by_id[improvement.id] = improvement

    records = list(by_id.values())
    stats = {
        "source_count": total,
        "validated": len(records),
        "duplicates_resolved": duplicates,
        "invalid_skipped": invalid,
    }
    return records, stats


async def _fetch_clio_items(query_fn: Any = None) -> list[dict[str, Any]]:
    fetch = query_fn or query_items
    try:
        result = fetch(IMPROVEMENTS_APP, strict=True)
        if asyncio.iscoroutine(result):
            result = await result
        elif hasattr(result, "__await__"):
            result = await result
    except Exception as exc:  # noqa: BLE001 — surface as migration error
        raise ImprovementMigrationError(f"failed to read improvements from Clio: {exc}") from exc
    if not isinstance(result, list):
        raise ImprovementMigrationError("Clio improvements query returned an invalid response")
    return result


def _build_plan(
    records: list[Improvement],
    existing_ids: set[str],
    *,
    skip_existing: bool,
) -> list[dict[str, Any]]:
    """Build a migration plan: create, update, or skip each improvement."""
    plan: list[dict[str, Any]] = []
    for record in sorted(records, key=lambda r: r.created_at):
        exists = record.id in existing_ids
        if exists:
            action = "skip" if skip_existing else "update"
        else:
            action = "create"
        plan.append(
            {
                "id": record.id,
                "title": record.title[:50],
                "status": record.status.value,
                "action": action,
            }
        )
    return plan


def _upsert_params(record: Improvement) -> tuple[Any, ...]:
    return (
        record.id,
        record.title,
        record.description,
        record.acceptance_criteria,
        record.priority.value,
        record.category,
        record.scope.value,
        record.evidence,
        record.proposer,
        record.status.value,
        record.story_id,
        record.epic_id,
        record.created_at,
        record.updated_at,
    )


def _write_backup(path: Path, rows: list[dict[str, Any]]) -> None:
    payload = {
        "format": BACKUP_FORMAT,
        "created_at": _now_iso(),
        "count": len(rows),
        "rows": rows,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")


def _read_backup(path: Path) -> list[dict[str, Any]]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ImprovementMigrationError(f"could not read backup file {path}: {exc}") from exc
    if not isinstance(payload, dict) or payload.get("format") != BACKUP_FORMAT:
        raise ImprovementMigrationError(f"invalid improvement backup file: {path}")
    rows = payload.get("rows")
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ImprovementMigrationError(f"invalid improvement backup rows in {path}")
    return rows


async def migrate_improvements(
    *,
    apply: bool = False,
    dry_run: bool | None = None,
    skip_existing: bool = False,
    backup_path: str | Path | None = None,
    items: list[dict[str, Any]] | None = None,
    query_fn: Any = None,
) -> dict[str, Any]:
    """Migrate Clio improvements into Postgres (dry-run by default).

    ``apply=False`` (or ``dry_run=True``) reads Clio and the current Postgres
    rows and reports the migration plan without writing. ``apply=True`` writes
    a pre-migration Postgres backup then upserts all improvements in one
    connection transaction; validation happens before any database connection
    is opened.
    """
    if dry_run is not None:
        apply = not dry_run
    backup = Path(backup_path) if backup_path is not None else Path(DEFAULT_BACKUP_FILE)
    source_items = items if items is not None else await _fetch_clio_items(query_fn)
    records, stats = _normalize_clio_items(source_items)

    if not apply:
        existing_rows: list[dict[str, Any]] = []
        warning = None
        try:
            from pg_store import get_connection

            with get_connection() as conn:
                existing_rows = _fetch_pg_rows(conn)
        except Exception as exc:  # noqa: BLE001 — dry-run works even before DB setup
            warning = f"Postgres not read for dry-run: {exc}"
        existing_ids = {row["id"] for row in existing_rows if row.get("id")}
        plan = _build_plan(records, existing_ids, skip_existing=skip_existing)
        would_migrate = [entry for entry in plan if entry["action"] != "skip"]
        result = {
            "mode": "dry-run",
            "source": f"clio:{IMPROVEMENTS_APP}",
            "target": "postgres:improvements",
            "backup_file": None,
            "written": 0,
            "total_source": stats["source_count"],
            "validated": stats["validated"],
            "duplicates_resolved": stats["duplicates_resolved"],
            "invalid_skipped": stats["invalid_skipped"],
            "improvements": plan,
            "would_migrate": [entry["id"] for entry in would_migrate],
            "would_create": [e["id"] for e in plan if e["action"] == "create"],
            "would_update": [e["id"] for e in plan if e["action"] == "update"],
            "would_skip": [e["id"] for e in plan if e["action"] == "skip"],
            "existing_count": len(existing_ids),
        }
        if warning:
            result["warning"] = warning
        return result

    from pg_store import get_connection

    with get_connection() as conn:
        conn.execute(IMPROVEMENTS_SCHEMA)
        existing_rows = _fetch_pg_rows(conn)
        existing_ids = {row["id"] for row in existing_rows if row.get("id")}
        plan = _build_plan(records, existing_ids, skip_existing=skip_existing)
        _write_backup(backup, existing_rows)

        by_id = {record.id: record for record in records}
        written = 0
        for entry in plan:
            if entry["action"] == "skip":
                continue
            record = by_id[entry["id"]]
            conn.execute(UPSERT_IMPROVEMENT_SQL, _upsert_params(record))
            written += 1

    return {
        "mode": "apply",
        "source": f"clio:{IMPROVEMENTS_APP}",
        "target": "postgres:improvements",
        "backup_file": str(backup),
        "written": written,
        "total_source": stats["source_count"],
        "validated": stats["validated"],
        "duplicates_resolved": stats["duplicates_resolved"],
        "invalid_skipped": stats["invalid_skipped"],
        "improvements": plan,
        "created": [e["id"] for e in plan if e["action"] == "create"],
        "updated": [e["id"] for e in plan if e["action"] == "update"],
        "skipped": [e["id"] for e in plan if e["action"] == "skip"],
    }


def rollback_migration(
    backup_path: str | Path = DEFAULT_BACKUP_FILE,
) -> dict[str, Any]:
    """Restore the Postgres improvements table to its pre-migration backup state."""
    path = Path(backup_path)
    rows = _read_backup(path)
    backup_ids = {row.get("id") for row in rows if row.get("id")}

    from pg_store import get_connection

    removed: list[str] = []
    with get_connection() as conn:
        current_rows = _fetch_pg_rows(conn)
        current_ids = {row["id"] for row in current_rows if row.get("id")}
        for improvement_id in sorted(current_ids - backup_ids, reverse=True):
            conn.execute("DELETE FROM improvements WHERE id = %s", (improvement_id,))
            removed.append(improvement_id)

        for row in rows:
            params = (
                row.get("id"),
                row.get("title"),
                row.get("description"),
                row.get("acceptance_criteria"),
                row.get("priority"),
                row.get("category"),
                row.get("scope"),
                row.get("evidence"),
                row.get("proposer"),
                row.get("status"),
                row.get("story_id"),
                row.get("epic_id"),
                row.get("created_at"),
                row.get("updated_at"),
            )
            conn.execute(RESTORE_IMPROVEMENT_SQL, params)

    return {
        "mode": "rollback",
        "backup_file": str(path),
        "removed": removed,
        "restored": len(rows),
        "total_backup_rows": len(rows),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Migrate improvement records from Clio KV to Postgres improvements table (default: dry-run)."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--apply",
        action="store_true",
        help="write a backup snapshot and upsert all improvements into Postgres",
    )
    mode.add_argument(
        "--rollback",
        action="store_true",
        help="restore Postgres improvements table from the backup snapshot",
    )
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="explicit dry-run (default): report the migration plan without writing",
    )
    parser.add_argument(
        "--backup-file",
        default=os.getenv("IMPROVEMENTS_MIGRATION_BACKUP_FILE") or DEFAULT_BACKUP_FILE,
        help=f"backup snapshot path (default: {DEFAULT_BACKUP_FILE})",
    )
    parser.add_argument(
        "--skip-existing",
        action="store_true",
        help="skip improvements already present in Postgres instead of updating them",
    )
    parser.add_argument(
        "--database-url",
        default=None,
        help="optional HESTIA_DATABASE_URL override for this run",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.database_url:
        os.environ["HESTIA_DATABASE_URL"] = args.database_url
        try:
            from config import settings

            settings.database_url = args.database_url
        except Exception:  # pragma: no cover - settings import always available
            pass
    try:
        if args.rollback:
            result = rollback_migration(args.backup_file)
        else:
            result = asyncio.run(
                migrate_improvements(
                    apply=args.apply,
                    skip_existing=args.skip_existing,
                    backup_path=args.backup_file,
                )
            )
    except ImprovementMigrationError as exc:
        print(json.dumps({"error": str(exc)}, indent=2, sort_keys=True), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
