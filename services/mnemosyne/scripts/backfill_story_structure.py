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
from pathlib import Path
from typing import Any, Callable, Sequence
from urllib.parse import quote

logger = logging.getLogger(__name__)

DEFAULT_DB_PATH = os.getenv("MNEMOSYNE_DB_PATH", "/data/mnemosyne.db")
DRY_RUN_BANNER = "DRY RUN — no changes written"
ACCEPTANCE_CRITERIA_RE = re.compile(
    r"(?im)^\s*(?:#{1,6}\s*)?(?:\d+\.\s*)?acceptance criteria\b"
)


def _description_has_acceptance_criteria(description: Any) -> bool:
    if not isinstance(description, str):
        return False
    return bool(ACCEPTANCE_CRITERIA_RE.search(description))


def count_stories_missing_acceptance_criteria(conn: sqlite3.Connection) -> int:
    """Return the count of stories whose description lacks acceptance criteria."""
    count = 0
    for row in conn.execute("SELECT description FROM issues").fetchall():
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


def open_readonly_store(db_path: str) -> sqlite3.Connection:
    """Open an existing SQLite store in read-only mode."""
    return sqlite3.connect(f"file:{quote(Path(db_path).as_posix())}?mode=ro", uri=True)


def _connect(db_path: str | None = None) -> sqlite3.Connection:
    conn = open_readonly_store(db_path or DEFAULT_DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser for the dry-run audit."""
    parser = argparse.ArgumentParser(
        description="Read-only story-structure backfill audit (dry-run)"
    )
    parser.add_argument(
        "--db",
        default=DEFAULT_DB_PATH,
        help="Path to the Mnemosyne SQLite issue store",
    )
    return parser


def _safe_count(
    label: str,
    counter: Callable[[sqlite3.Connection], int],
    conn: sqlite3.Connection,
) -> int:
    """Run a read-only count helper fail-soft, warning and returning 0 on error."""
    try:
        return counter(conn)
    except Exception as exc:  # noqa: BLE001 — optional dry-run counts must not crash
        logger.warning("Could not count %s stories: %s", label, exc)
        return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Report missing acceptance criteria and parents without changing the store."""
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO)
    try:
        conn = _connect(args.db)
    except sqlite3.Error as exc:
        logger.warning("Could not read the Mnemosyne store: %s", exc)
        missing = unparented = 0
    except Exception as exc:  # noqa: BLE001 — unrecoverable setup error
        logger.error("Backfill dry-run setup failed: %s", exc)
        return 1
    else:
        try:
            missing = _safe_count(
                "acceptance criteria", count_stories_missing_acceptance_criteria, conn
            )
            unparented = _safe_count("unparented", count_unparented_stories, conn)
        finally:
            conn.close()

    lines = [
        DRY_RUN_BANNER,
        f"Stories missing acceptance criteria: {missing}",
        f"Unparented stories: {unparented}",
    ]
    for line in lines:
        print(line)
        logger.info(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
