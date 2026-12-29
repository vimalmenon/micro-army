#!/usr/bin/env python3
"""Migrate agent registry records from Clio KV to the Postgres ``agents`` table (COM-44).

Source: Clio app partition ``agents`` (DynamoDB-backed KV store).
Target: ``agents`` table created by :mod:`agents_pg` (COM-42).

The CLI defaults to dry-run: it reads Clio, validates every record, compares
with the current Postgres rows, and reports what would be created/updated
without writing anything. ``--apply`` snapshots the pre-migration Postgres rows
to a backup file, then upserts all agents in a single transaction (so a
validation or write failure leaves no partial writes). ``--rollback`` restores
the Postgres table to the state captured in that backup file.

Usage::

    cd services/hestia
    PYTHONPATH=src:../.. python3 scripts/migrate_agents_clio_to_postgres.py
    PYTHONPATH=src:../.. python3 scripts/migrate_agents_clio_to_postgres.py --apply
    PYTHONPATH=src:../.. python3 scripts/migrate_agents_clio_to_postgres.py --rollback --backup-file agents-backup.json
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
from typing import Any, Iterable, Sequence

HESTIA_PATH = Path(__file__).resolve().parents[1]
REPO_ROOT = HESTIA_PATH.parents[1]
sys.path[:0] = [str(HESTIA_PATH / "src"), str(REPO_ROOT)]

from agent_registry import (
    AGENT_REGISTRY_APP,
    AgentRegistryRecord,
    record_from_document,
    validate_registry,
)
from agents_pg import SCHEMA as AGENTS_SCHEMA
from clio_client import query_items

logger = logging.getLogger(__name__)

DEFAULT_BACKUP_FILE = "agents-clio-migration-backup.json"
BACKUP_FORMAT = "hestia-agents-clio-migration-backup/v1"

AGENT_COLUMNS = (
    "id",
    "agent_id",
    "name",
    "role",
    "responsibilities",
    "parent_id",
    "profile_enabled",
    "objectives",
    "lessons_enabled",
    "inherits_objectives",
    "deleted",
    "created_at",
    "updated_at",
)

SELECT_AGENTS_SQL = (
    "SELECT id, agent_id, name, role, responsibilities, parent_id, "
    "profile_enabled, objectives, lessons_enabled, inherits_objectives, "
    "deleted, created_at, updated_at FROM agents ORDER BY agent_id"
)

UPSERT_AGENT_SQL = """
INSERT INTO agents (
    agent_id, name, role, responsibilities, parent_id,
    profile_enabled, objectives, lessons_enabled, inherits_objectives,
    created_at, updated_at
) VALUES (
    %s, %s, %s, %s::jsonb,
    (SELECT id FROM agents WHERE agent_id = %s),
    %s, %s::jsonb, %s, %s, %s, %s
)
ON CONFLICT (agent_id) DO UPDATE SET
    name = EXCLUDED.name,
    role = EXCLUDED.role,
    responsibilities = EXCLUDED.responsibilities,
    parent_id = EXCLUDED.parent_id,
    profile_enabled = EXCLUDED.profile_enabled,
    objectives = EXCLUDED.objectives,
    lessons_enabled = EXCLUDED.lessons_enabled,
    inherits_objectives = EXCLUDED.inherits_objectives,
    deleted = FALSE,
    updated_at = EXCLUDED.updated_at
"""

RESTORE_AGENT_SQL = """
INSERT INTO agents (
    id, agent_id, name, role, responsibilities, parent_id, profile_enabled,
    objectives, lessons_enabled, inherits_objectives, deleted,
    created_at, updated_at
) VALUES (
    %s::uuid, %s, %s, %s, %s::jsonb, %s::uuid, %s,
    %s::jsonb, %s, %s, %s, %s::timestamptz, %s::timestamptz
)
ON CONFLICT (agent_id) DO UPDATE SET
    id = EXCLUDED.id,
    name = EXCLUDED.name,
    role = EXCLUDED.role,
    responsibilities = EXCLUDED.responsibilities,
    parent_id = EXCLUDED.parent_id,
    profile_enabled = EXCLUDED.profile_enabled,
    objectives = EXCLUDED.objectives,
    lessons_enabled = EXCLUDED.lessons_enabled,
    inherits_objectives = EXCLUDED.inherits_objectives,
    deleted = EXCLUDED.deleted,
    created_at = EXCLUDED.created_at,
    updated_at = EXCLUDED.updated_at
"""


class AgentMigrationError(RuntimeError):
    """Raised when the agent migration cannot run or complete."""


class AgentValidationError(AgentMigrationError):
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


def _parse_json_value(value: Any) -> Any:
    """Parse a JSONB string into a Python value when needed."""
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return value
    return value


def _row_to_dict(row: Any) -> dict[str, Any]:
    if isinstance(row, dict):
        return {column: _jsonable(row.get(column)) for column in AGENT_COLUMNS}
    return {
        column: _jsonable(row[index]) if index < len(row) else None
        for index, column in enumerate(AGENT_COLUMNS)
    }


def _fetch_pg_rows(conn: Any) -> list[dict[str, Any]]:
    result = conn.execute(SELECT_AGENTS_SQL)
    rows = result.fetchall()
    return [_row_to_dict(row) for row in rows or []]


def _record_from_clio_item(item: Any, index: int) -> AgentRegistryRecord | None:
    if not isinstance(item, dict):
        return None
    if item.get("deleted") is True:
        return None
    return record_from_document(item)


def _normalize_clio_items(
    items: Iterable[Any],
) -> tuple[list[AgentRegistryRecord], dict[str, Any]]:
    """Convert Clio items into validated, deduplicated registry records."""
    by_id: dict[str, AgentRegistryRecord] = {}
    errors: list[str] = []
    duplicates = 0
    tombstones = 0
    total = 0

    for index, item in enumerate(items or []):
        total += 1
        if isinstance(item, dict) and item.get("deleted") is True:
            tombstones += 1
            continue
        record = _record_from_clio_item(item, index)
        if record is None:
            raw_id = item.get("agent_id") or item.get("id") if isinstance(item, dict) else None
            errors.append(
                f"item #{index} ({raw_id!r}): malformed or missing required agent fields"
            )
            continue
        if record.agent_id in by_id:
            duplicates += 1
        by_id[record.agent_id] = record

    if errors:
        raise AgentValidationError(
            "agent data integrity validation failed: " + "; ".join(errors[:10])
        )

    records = list(by_id.values())
    try:
        validate_registry(records)
    except ValueError as exc:
        raise AgentValidationError(f"agent data integrity validation failed: {exc}") from exc

    stats = {
        "source_count": total,
        "validated": len(records),
        "duplicates_resolved": duplicates,
        "tombstones_skipped": tombstones,
    }
    return records, stats


def _parent_first(records: Sequence[AgentRegistryRecord]) -> list[AgentRegistryRecord]:
    """Order records parents before children for FK-safe upserts."""
    by_id = {record.agent_id: record for record in records}
    ordered: list[AgentRegistryRecord] = []
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(record: AgentRegistryRecord) -> None:
        if record.agent_id in visited:
            return
        if record.agent_id in visiting:
            raise AgentValidationError(
                f"agent hierarchy cycle detected at {record.agent_id}"
            )
        visiting.add(record.agent_id)
        if record.parent_id and record.parent_id in by_id:
            visit(by_id[record.parent_id])
        visiting.remove(record.agent_id)
        visited.add(record.agent_id)
        ordered.append(record)

    for record in sorted(records, key=lambda item: item.agent_id):
        visit(record)
    return ordered


def _profile_bool(record: AgentRegistryRecord) -> bool:
    return bool(record.profile_enabled)


def _upsert_params(record: AgentRegistryRecord) -> tuple[Any, ...]:
    now = _now_iso()
    return (
        record.agent_id,
        record.name,
        record.role,
        json.dumps(record.responsibilities),
        record.parent_id,
        _profile_bool(record),
        json.dumps(record.objectives),
        record.lessons_enabled,
        record.inherits_objectives,
        now,
        now,
    )


async def _fetch_clio_items(query_fn: Any = None) -> list[dict[str, Any]]:
    fetch = query_fn or query_items
    try:
        result = fetch(AGENT_REGISTRY_APP, strict=True)
        if asyncio.iscoroutine(result):
            result = await result
        elif hasattr(result, "__await__"):
            result = await result
    except Exception as exc:  # noqa: BLE001 — surface as migration error
        raise AgentMigrationError(f"failed to read agents from Clio: {exc}") from exc
    if not isinstance(result, list):
        raise AgentMigrationError("Clio agents query returned an invalid response")
    return result


def _build_plan(
    records: Sequence[AgentRegistryRecord],
    existing_ids: set[str],
    *,
    skip_existing: bool,
) -> list[dict[str, Any]]:
    ordered = _parent_first(records)
    plan: list[dict[str, Any]] = []
    for record in ordered:
        exists = record.agent_id in existing_ids
        if exists:
            action = "skip" if skip_existing else "update"
        else:
            action = "create"
        plan.append(
            {
                "agent_id": record.agent_id,
                "action": action,
                "parent_id": record.parent_id,
            }
        )
    return plan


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
        raise AgentMigrationError(f"could not read backup file {path}: {exc}") from exc
    if not isinstance(payload, dict) or payload.get("format") != BACKUP_FORMAT:
        raise AgentMigrationError(f"invalid agent backup file: {path}")
    rows = payload.get("rows")
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise AgentMigrationError(f"invalid agent backup rows in {path}")
    return rows


def _order_backup_rows(rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Order backup rows parents-before-children using UUID parent_id/id."""
    by_id = {row.get("id"): row for row in rows}
    ordered: list[dict[str, Any]] = []
    visiting: set[Any] = set()
    visited: set[Any] = set()

    def visit(row: dict[str, Any]) -> None:
        row_id = row.get("id")
        if row_id in visited:
            return
        if row_id in visiting:
            return  # malformed pre-state cycle; keep original order
        visiting.add(row_id)
        parent_id = row.get("parent_id")
        if parent_id in by_id and parent_id != row_id:
            visit(by_id[parent_id])
        visiting.discard(row_id)
        visited.add(row_id)
        ordered.append(row)

    for row in rows:
        visit(row)
    return ordered


async def migrate_agents(
    *,
    apply: bool = False,
    dry_run: bool | None = None,
    skip_existing: bool = False,
    backup_path: str | Path | None = None,
    items: list[dict[str, Any]] | None = None,
    query_fn: Any = None,
) -> dict[str, Any]:
    """Migrate Clio agents into Postgres (dry-run by default).

    ``apply=False`` (or ``dry_run=True``) reads Clio and the current Postgres
    rows and reports the migration plan without writing. ``apply=True`` writes
    a pre-migration Postgres backup then upserts all agents in one connection
    transaction; validation happens before any database connection is opened.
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
        existing_ids = {row["agent_id"] for row in existing_rows if row.get("agent_id")}
        plan = _build_plan(records, existing_ids, skip_existing=skip_existing)
        would_migrate = [entry for entry in plan if entry["action"] != "skip"]
        result = {
            "mode": "dry-run",
            "source": f"clio:{AGENT_REGISTRY_APP}",
            "target": "postgres:agents",
            "backup_file": None,
            "written": 0,
            "total_source": stats["source_count"],
            "validated": stats["validated"],
            "duplicates_resolved": stats["duplicates_resolved"],
            "tombstones_skipped": stats["tombstones_skipped"],
            "agents": plan,
            "would_migrate": [entry["agent_id"] for entry in would_migrate],
            "would_create": [e["agent_id"] for e in plan if e["action"] == "create"],
            "would_update": [e["agent_id"] for e in plan if e["action"] == "update"],
            "would_skip": [e["agent_id"] for e in plan if e["action"] == "skip"],
            "existing_count": len(existing_ids),
        }
        if warning:
            result["warning"] = warning
        return result

    from pg_store import get_connection

    with get_connection() as conn:
        conn.execute(AGENTS_SCHEMA)
        existing_rows = _fetch_pg_rows(conn)
        existing_ids = {row["agent_id"] for row in existing_rows if row.get("agent_id")}
        plan = _build_plan(records, existing_ids, skip_existing=skip_existing)
        _write_backup(backup, existing_rows)

        by_id = {record.agent_id: record for record in records}
        written = 0
        for entry in plan:
            if entry["action"] == "skip":
                continue
            record = by_id[entry["agent_id"]]
            conn.execute(UPSERT_AGENT_SQL, _upsert_params(record))
            written += 1

    return {
        "mode": "apply",
        "source": f"clio:{AGENT_REGISTRY_APP}",
        "target": "postgres:agents",
        "backup_file": str(backup),
        "written": written,
        "total_source": stats["source_count"],
        "validated": stats["validated"],
        "duplicates_resolved": stats["duplicates_resolved"],
        "tombstones_skipped": stats["tombstones_skipped"],
        "agents": plan,
        "created": [e["agent_id"] for e in plan if e["action"] == "create"],
        "updated": [e["agent_id"] for e in plan if e["action"] == "update"],
        "skipped": [e["agent_id"] for e in plan if e["action"] == "skip"],
    }


def rollback_migration(
    backup_path: str | Path = DEFAULT_BACKUP_FILE,
) -> dict[str, Any]:
    """Restore the Postgres agents table to its pre-migration backup state."""
    path = Path(backup_path)
    rows = _read_backup(path)
    backup_ids = {row.get("agent_id") for row in rows if row.get("agent_id")}

    from pg_store import get_connection

    removed: list[str] = []
    with get_connection() as conn:
        current_rows = _fetch_pg_rows(conn)
        current_ids = {row["agent_id"] for row in current_rows if row.get("agent_id")}
        for agent_id in sorted(current_ids - backup_ids, reverse=True):
            conn.execute("DELETE FROM agents WHERE agent_id = %s", (agent_id,))
            removed.append(agent_id)

        for row in _order_backup_rows(rows):
            params = (
                row.get("id"),
                row.get("agent_id"),
                row.get("name"),
                row.get("role"),
                _parse_json_value(row.get("responsibilities")),
                row.get("parent_id"),
                bool(row.get("profile_enabled", True)),
                _parse_json_value(row.get("objectives")),
                bool(row.get("lessons_enabled", True)),
                bool(row.get("inherits_objectives", True)),
                bool(row.get("deleted", False)),
                row.get("created_at"),
                row.get("updated_at"),
            )
            # JSONB params need JSON text, not Python objects.
            params = (
                params[0],
                params[1],
                params[2],
                params[3],
                json.dumps(params[4]) if not isinstance(params[4], str) else params[4],
                params[5],
                params[6],
                json.dumps(params[7]) if not isinstance(params[7], str) else params[7],
                params[8],
                params[9],
                params[10],
                params[11],
                params[12],
            )
            conn.execute(RESTORE_AGENT_SQL, params)

    return {
        "mode": "rollback",
        "backup_file": str(path),
        "removed": removed,
        "restored": len(rows),
        "total_backup_rows": len(rows),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Migrate agent registry records from Clio KV to Postgres agents table (default: dry-run)."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--apply",
        action="store_true",
        help="write a backup snapshot and upsert all agents into Postgres",
    )
    mode.add_argument(
        "--rollback",
        action="store_true",
        help="restore Postgres agents table from the backup snapshot",
    )
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="explicit dry-run (default): report the migration plan without writing",
    )
    parser.add_argument(
        "--backup-file",
        default=os.getenv("AGENTS_MIGRATION_BACKUP_FILE") or DEFAULT_BACKUP_FILE,
        help=f"backup snapshot path (default: {DEFAULT_BACKUP_FILE})",
    )
    parser.add_argument(
        "--skip-existing",
        action="store_true",
        help="skip agents already present in Postgres instead of updating them",
    )
    parser.add_argument(
        "--database-url",
        default=None,
        help="optional HESTIA_DATABASE_URL override for this run",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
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
                migrate_agents(
                    apply=args.apply,
                    skip_existing=args.skip_existing,
                    backup_path=args.backup_file,
                )
            )
    except AgentMigrationError as exc:
        print(json.dumps({"error": str(exc)}, indent=2, sort_keys=True), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
