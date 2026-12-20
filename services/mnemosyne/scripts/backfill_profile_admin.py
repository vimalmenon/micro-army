"""Backfill ``profile:admin`` labels onto issues with no profile label.

Uses Mnemosyne's existing DB access layer (``db.get_connection``), defaults to a
read-only dry-run that prints scanned/skipped/updated counts, and with
``--apply`` adds ``profile:admin`` to every issue that carries no ``profile:*``
label inside a single transaction. Any exception during apply rolls the
transaction back and propagates.
"""

from __future__ import annotations

import argparse
import logging
from collections.abc import Mapping
from typing import Any, Iterable, Sequence

import db

from shared.profiles import DEFAULT_STORY_PROFILE, PROFILE_LABEL_PREFIX, profile_label

logger = logging.getLogger(__name__)

DRY_RUN_LINE = "Dry run — no changes written"
PROFILE_ADMIN_LABEL = profile_label(DEFAULT_STORY_PROFILE)


def _row_value(row: Any, key: str, index: int) -> Any:
    """Read a row column by name or index for Mapping or sqlite3.Row-like rows."""
    if isinstance(row, Mapping):
        return row.get(key)
    try:
        return row[key]
    except (KeyError, IndexError, TypeError):
        try:
            return row[index]
        except (KeyError, IndexError, TypeError):
            return None


def scan_issues(conn: Any) -> list[dict[str, Any]]:
    """Return every issue with its labels using the existing DB connection."""
    rows = conn.execute(
        "SELECT i.id AS identifier, l.label AS label "
        "FROM issues i LEFT JOIN issue_labels l ON l.issue_id = i.id "
        "ORDER BY i.id"
    ).fetchall()
    issues: dict[str, dict[str, Any]] = {}
    for row in rows:
        identifier = _row_value(row, "identifier", 0)
        if identifier is None:
            continue
        identifier_text = str(identifier)
        label = _row_value(row, "label", 1)
        entry = issues.setdefault(
            identifier_text, {"identifier": identifier_text, "labels": []}
        )
        if label:
            entry["labels"].append(str(label))
    return list(issues.values())


def classify_issue(issue: Mapping[str, Any]) -> str:
    """Return ``"skip"`` if any label starts with ``profile:``, else ``"update"``."""
    labels = issue.get("labels") if isinstance(issue, Mapping) else None
    if isinstance(labels, (list, tuple)):
        for label in labels:
            if isinstance(label, str) and label.startswith(PROFILE_LABEL_PREFIX):
                return "skip"
    return "update"


def build_plan(issues: Iterable[Any]) -> dict[str, Any]:
    """Build scanned/skipped/update-id plan from scanned issue records."""
    scanned = 0
    skipped = 0
    updates: list[str] = []
    for issue in issues or ():
        if not isinstance(issue, Mapping):
            continue
        scanned += 1
        if classify_issue(issue) == "skip":
            skipped += 1
            continue
        identifier = issue.get("identifier")
        if isinstance(identifier, str) and identifier:
            updates.append(identifier)
    return {"scanned": scanned, "skipped": skipped, "updates": updates}


def run_backfill(*, apply_writes: bool = False, conn: Any = None) -> dict[str, int]:
    """Scan issues, report counts, and optionally apply labels transactionally."""
    owns_connection = conn is None
    if conn is None:
        conn = db.get_connection()
    try:
        issues = scan_issues(conn)
        plan = build_plan(issues)
        counts = {"scanned": plan["scanned"], "skipped": plan["skipped"], "updated": 0}
        if not apply_writes:
            print(
                f"Scanned: {counts['scanned']}, Skipped: {counts['skipped']}, Updated: 0"
            )
            print(DRY_RUN_LINE)
            return counts
        try:
            for identifier in plan["updates"]:
                conn.execute(
                    "INSERT OR IGNORE INTO issue_labels (issue_id, label) VALUES (?, ?)",
                    (identifier, PROFILE_ADMIN_LABEL),
                )
            conn.commit()
        except Exception:
            conn.rollback()
            logger.error("profile:admin backfill failed; rolled back", exc_info=True)
            raise
        counts["updated"] = len(plan["updates"])
        print(
            f"Scanned: {counts['scanned']}, Skipped: {counts['skipped']}, "
            f"Updated: {counts['updated']}"
        )
        return counts
    finally:
        if owns_connection:
            conn.close()


class _BackfillArgumentParser(argparse.ArgumentParser):
    """Parser exposing an explicit dry-run default for the backfill mode."""

    def parse_args(self, args: Sequence[str] | None = None, namespace: Any = None):
        parsed = super().parse_args(args, namespace)
        if not parsed.dry_run and not parsed.apply:
            parsed.dry_run = True
        elif parsed.apply:
            parsed.dry_run = False
        return parsed


def build_parser() -> argparse.ArgumentParser:
    parser = _BackfillArgumentParser(
        description="Backfill profile:admin labels (default: dry-run)"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="preview counts without writing (default)",
    )
    mode.add_argument(
        "--apply", action="store_true", help="write profile:admin in one transaction"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO)
    apply_writes = bool(args.apply) and not bool(args.dry_run)
    run_backfill(apply_writes=apply_writes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
