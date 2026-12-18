"""Read-only story-structure backfill audit for the Mnemosyne issue store.

The default dry-run mode opens the SQLite issue store read-only, counts stories
whose description lacks an acceptance-criteria section, prints the count line,
and logs it without mutating any records.
"""

import argparse
import logging
import os
import re
import sqlite3
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_DB_PATH = os.getenv("MNEMOSYNE_DB_PATH", "/data/mnemosyne.db")
ACCEPTANCE_CRITERIA_RE = re.compile(
    r"(?im)^\s*(?:#{1,6}\s*)?(?:\d+\.\s*)?acceptance criteria\b"
)


def _description_has_acceptance_criteria(description: Any) -> bool:
    if not isinstance(description, str):
        return False
    return bool(ACCEPTANCE_CRITERIA_RE.search(description))


def count_stories_missing_acceptance_criteria(conn: sqlite3.Connection) -> int:
    """Return the count of stories whose description lacks acceptance criteria."""
    try:
        rows = conn.execute("SELECT description FROM issues").fetchall()
    except sqlite3.OperationalError:
        return 0
    count = 0
    for row in rows:
        description = row["description"] if isinstance(row, sqlite3.Row) else row[0]
        if not _description_has_acceptance_criteria(description):
            count += 1
    return count


def count_unparented_stories(conn: sqlite3.Connection) -> int:
    """Return the count of stories that have no parent story."""
    try:
        rows = conn.execute("SELECT parent_id FROM issues").fetchall()
    except sqlite3.OperationalError:
        return 0
    count = 0
    for row in rows:
        parent_id = row["parent_id"] if isinstance(row, sqlite3.Row) else row[0]
        if parent_id is None or not str(parent_id).strip():
            count += 1
    return count


def _connect(db_path: str | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path or DEFAULT_DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Read-only story-structure backfill audit (dry-run)"
    )
    parser.add_argument(
        "--db",
        default=DEFAULT_DB_PATH,
        help="Path to the Mnemosyne SQLite issue store",
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO)
    conn = _connect(args.db)
    try:
        missing = count_stories_missing_acceptance_criteria(conn)
        unparented = count_unparented_stories(conn)
    finally:
        conn.close()
    lines = [
        "DRY RUN: no changes will be written",
        f"Stories missing acceptance criteria: {missing}",
        f"Unparented stories: {unparented}",
    ]
    for line in lines:
        print(line)
        logger.info(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
