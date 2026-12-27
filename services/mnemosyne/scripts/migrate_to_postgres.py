"""Migrate the Mnemosyne SQLite database to PostgreSQL with parity verification.

Dry-run is the default: read SQLite and print the planned row counts per table
without touching Postgres. ``--apply`` upserts every row (preserving ids and
timestamps), sets the ``issue-seq`` counter to the current maximum identifier
and verifies parity. Re-running ``--apply`` is idempotent because every write
uses ``INSERT ... ON CONFLICT ... DO UPDATE``. ``--verify`` compares SQLite and
Postgres (row counts, max identifier and per-issue checksums) and exits non-zero
on mismatch. The database URL and password are never printed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
from pathlib import Path
from urllib.parse import urlsplit

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import config  # noqa: E402

DRY_RUN_LINE = "Dry run — no changes written"
_IDENTIFIER = re.compile(r"COM-([0-9]+)")
BATCH_SIZE = 500

TABLE_NAMES = (
    "issues",
    "issue_comments",
    "issue_history",
    "issue_labels",
    "seq",
    "users",
)

ISSUE_COLUMNS = (
    "id",
    "title",
    "description",
    "state",
    "priority",
    "parent_id",
    "url",
    "created_at",
    "created_by",
    "started_at",
    "completed_at",
    "grooming_started_at",
    "grooming_completed_at",
    "assignee",
    "linear_id",
    "qa_verdict",
    "qa_findings",
    "qa_evidence",
    "qa_reviewed_at",
    "qa_reviewer",
    "qa_submission_token",
    "qa_specs_revision",
    "acceptance_criteria",
    "test_notes",
    "ux_reviews",
)
COMMENT_COLUMNS = ("id", "issue_id", "author", "body", "created_at")
HISTORY_COLUMNS = ("id", "issue_id", "field", "old_value", "new_value", "actor", "at")
LABEL_COLUMNS = ("issue_id", "label")
SEQ_COLUMNS = ("id", "value")
USER_COLUMNS = ("id", "name", "email")

TABLE_COLUMNS: dict[str, tuple[str, ...]] = {
    "issues": ISSUE_COLUMNS,
    "issue_comments": COMMENT_COLUMNS,
    "issue_history": HISTORY_COLUMNS,
    "issue_labels": LABEL_COLUMNS,
    "seq": SEQ_COLUMNS,
    "users": USER_COLUMNS,
}

TABLE_CONFLICT_COLUMNS: dict[str, tuple[str, ...]] = {
    "issues": ("id",),
    "issue_comments": ("id",),
    "issue_history": ("id",),
    "issue_labels": ("issue_id", "label"),
    "seq": ("id",),
    "users": ("id",),
}

ISSUE_DEFAULTS: dict[str, object] = {
    "title": "",
    "description": "",
    "state": "Backlog",
    "priority": None,
    "parent_id": None,
    "url": None,
    "created_at": None,
    "created_by": None,
    "started_at": None,
    "completed_at": None,
    "grooming_started_at": None,
    "grooming_completed_at": None,
    "assignee": None,
    "linear_id": None,
    "qa_verdict": None,
    "qa_findings": "",
    "qa_evidence": "[]",
    "qa_reviewed_at": None,
    "qa_reviewer": None,
    "qa_submission_token": None,
    "qa_specs_revision": None,
    "acceptance_criteria": "",
    "test_notes": "",
    "ux_reviews": "[]",
}

POSTGRES_SCHEMA = """
CREATE TABLE IF NOT EXISTS issues (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT 'Backlog',
    priority INTEGER,
    parent_id TEXT,
    url TEXT,
    created_at TEXT,
    created_by TEXT,
    started_at TEXT,
    completed_at TEXT,
    grooming_started_at TEXT,
    grooming_completed_at TEXT,
    assignee TEXT,
    linear_id TEXT,
    qa_verdict TEXT,
    qa_findings TEXT NOT NULL DEFAULT '',
    qa_evidence TEXT NOT NULL DEFAULT '[]',
    qa_reviewed_at TEXT,
    qa_reviewer TEXT,
    qa_submission_token TEXT,
    qa_specs_revision TEXT,
    acceptance_criteria TEXT NOT NULL DEFAULT '',
    test_notes TEXT NOT NULL DEFAULT '',
    ux_reviews TEXT NOT NULL DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS issue_comments (
    id TEXT PRIMARY KEY,
    issue_id TEXT NOT NULL,
    author TEXT,
    body TEXT NOT NULL DEFAULT '',
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS issue_history (
    id TEXT PRIMARY KEY,
    issue_id TEXT NOT NULL,
    field TEXT NOT NULL,
    old_value TEXT,
    new_value TEXT,
    actor TEXT,
    at TEXT
);

CREATE TABLE IF NOT EXISTS issue_labels (
    issue_id TEXT NOT NULL,
    label TEXT NOT NULL,
    PRIMARY KEY (issue_id, label)
);

CREATE TABLE IF NOT EXISTS seq (
    id TEXT PRIMARY KEY,
    value INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    name TEXT,
    email TEXT UNIQUE
);

CREATE INDEX IF NOT EXISTS idx_issues_state ON issues(state);
CREATE INDEX IF NOT EXISTS idx_issues_parent_id ON issues(parent_id);
CREATE INDEX IF NOT EXISTS idx_issue_comments_issue_id ON issue_comments(issue_id);
CREATE INDEX IF NOT EXISTS idx_issue_history_issue_id_at ON issue_history(issue_id, at);
CREATE INDEX IF NOT EXISTS idx_issue_labels_label ON issue_labels(label);
CREATE INDEX IF NOT EXISTS idx_issue_labels_issue_id ON issue_labels(issue_id);
CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);
"""


class MigrationVerificationError(RuntimeError):
    """Raised when SQLite/Postgres parity verification finds any mismatch."""


def build_upsert_sql(
    table: str,
    columns: tuple[str, ...] | list[str],
    conflict_columns: tuple[str, ...] | list[str] | None = None,
) -> str:
    """Build an idempotent INSERT ... ON CONFLICT ... DO UPDATE statement."""
    columns = tuple(columns)
    conflict = tuple(conflict_columns or TABLE_CONFLICT_COLUMNS.get(table, (columns[0],)))
    cols_sql = ", ".join(columns)
    placeholders = ", ".join(["%s"] * len(columns))
    conflict_sql = ", ".join(conflict)
    updates = [col for col in columns if col not in conflict]
    if updates:
        action = "DO UPDATE SET " + ", ".join(
            f"{col} = EXCLUDED.{col}" for col in updates
        )
    else:
        action = "DO NOTHING"
    return (
        f"INSERT INTO {table} ({cols_sql}) VALUES ({placeholders}) "
        f"ON CONFLICT ({conflict_sql}) {action}"
    )


UPSERT_SQL: dict[str, str] = {
    table: build_upsert_sql(table, TABLE_COLUMNS[table])
    for table in TABLE_NAMES
}


def redact_url(text: str) -> str:
    """Remove database URL credentials from any string before printing it."""
    if not text:
        return text
    cleaned = re.sub(r"(?i)(password\s*=\s*)([^\s]+)", r"\1***", text)
    cleaned = re.sub(
        r"(?i)((?:postgres(?:ql)?|postgresql\+[a-z0-9_]+)://[^:/@\s]+:)([^@\s]+)(@)",
        r"\1***\3",
        cleaned,
    )
    cleaned = re.sub(r"(?i)(://[^:/@\s]+:)([^@\s]+)(@)", r"\1***\3", cleaned)
    return cleaned


def _unpad(identifier: str) -> str:
    match = _IDENTIFIER.fullmatch(identifier or "")
    return f"COM-{match[1].lstrip('0') or '0'}" if match else identifier


def _identifier_number(identifier: str) -> int:
    match = _IDENTIFIER.fullmatch(identifier or "")
    return int(match[1]) if match else 0


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def map_issue_row(row: dict) -> dict:
    """Map a SQLite/Postgres issue row onto the canonical issue columns."""
    mapped: dict[str, object] = {}
    for column in ISSUE_COLUMNS:
        if column in row:
            mapped[column] = row[column]
        elif column in ISSUE_DEFAULTS:
            mapped[column] = ISSUE_DEFAULTS[column]
        else:
            mapped[column] = None
    return mapped


def map_row(table: str, row: dict) -> dict:
    """Map one raw row for any of the six tables onto canonical columns."""
    if table == "issues":
        return map_issue_row(row)
    if table == "issue_comments":
        return {
            "id": row.get("id"),
            "issue_id": row.get("issue_id"),
            "author": row.get("author"),
            "body": row.get("body") if row.get("body") is not None else "",
            "created_at": row.get("created_at"),
        }
    if table == "issue_history":
        return {
            "id": row.get("id"),
            "issue_id": row.get("issue_id"),
            "field": row.get("field") if row.get("field") is not None else "",
            "old_value": row.get("old_value"),
            "new_value": row.get("new_value"),
            "actor": row.get("actor"),
            "at": row.get("at"),
        }
    if table == "issue_labels":
        return {"issue_id": row.get("issue_id"), "label": row.get("label")}
    if table == "seq":
        return {
            "id": row.get("id"),
            "value": int(row.get("value") or 0),
        }
    if table == "users":
        return {
            "id": row.get("id"),
            "name": row.get("name"),
            "email": row.get("email"),
        }
    raise ValueError(f"unknown table {table!r}")


class SourceData:
    def __init__(
        self,
        *,
        db_path: str,
        issues: list[dict],
        comments: list[dict],
        history: list[dict],
        labels: list[dict],
        seq: list[dict],
        users: list[dict],
    ) -> None:
        self.db_path = db_path
        self.issues = issues
        self.comments = comments
        self.history = history
        self.labels = labels
        self.seq = seq
        self.users = users

    def tables(self) -> dict[str, list[dict]]:
        return {
            "issues": self.issues,
            "issue_comments": self.comments,
            "issue_history": self.history,
            "issue_labels": self.labels,
            "seq": self.seq,
            "users": self.users,
        }

    @property
    def max_identifier(self) -> int:
        return max(
            (_identifier_number(issue.get("id", "")) for issue in self.issues),
            default=0,
        )

    @property
    def seq_value(self) -> int:
        for row in self.seq:
            if row.get("id") == "issue-seq":
                return int(row.get("value") or 0)
        return 0

    def expected_counts(self) -> dict[str, int]:
        return {
            "issues": len(self.issues),
            "issue_comments": len(self.comments),
            "issue_history": len(self.history),
            "issue_labels": len(self.labels),
            "seq": len(self.seq),
            "users": len(self.users),
        }


def read_sqlite(db_path: str) -> SourceData:
    """Read the six Mnemosyne tables from SQLite preserving ids and timestamps."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        tables: dict[str, list[dict]] = {}
        for table in TABLE_NAMES:
            existing = _table_columns(conn, table)
            if not existing:
                tables[table] = []
                continue
            order = ", ".join(TABLE_COLUMNS[table][:2])
            rows = conn.execute(f"SELECT * FROM {table} ORDER BY {order}").fetchall()
            tables[table] = [
                map_row(table, {key: row[key] for key in row.keys()}) for row in rows
            ]
    finally:
        conn.close()
    return SourceData(
        db_path=db_path,
        issues=tables["issues"],
        comments=tables["issue_comments"],
        history=tables["issue_history"],
        labels=tables["issue_labels"],
        seq=tables["seq"],
        users=tables["users"],
    )


def _canonicalize(value):
    if isinstance(value, dict):
        return {str(key): _canonicalize(val) for key, val in sorted(value.items())}
    if isinstance(value, (list, tuple)):
        return [_canonicalize(item) for item in value]
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return value


def _normalize_evidence(value):
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            return value
        return parsed
    return value


def issue_checksum(
    issue: dict,
    labels: list | tuple = (),
    comments: list | tuple = (),
    history: list | tuple = (),
) -> str:
    """Deterministic per-issue sha256 over the issue plus labels/comments/history."""
    issue_norm = dict(issue)
    if "qa_evidence" in issue_norm:
        issue_norm["qa_evidence"] = _normalize_evidence(issue_norm["qa_evidence"])

    def _label_item(item):
        if isinstance(item, dict):
            return _canonicalize(item)
        if isinstance(item, (list, tuple)) and len(item) == 2:
            return {"issue_id": item[0], "label": item[1]}
        return _canonicalize(item)

    label_items = sorted(
        (_canonicalize(_label_item(item)) for item in labels),
        key=lambda item: json.dumps(item, sort_keys=True, default=str),
    )
    comment_items = sorted(
        (_canonicalize(item) for item in comments),
        key=lambda item: json.dumps(item, sort_keys=True, default=str),
    )
    history_items = sorted(
        (_canonicalize(item) for item in history),
        key=lambda item: json.dumps(item, sort_keys=True, default=str),
    )
    payload = {
        "issue": _canonicalize(issue_norm),
        "labels": label_items,
        "comments": comment_items,
        "history": history_items,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


# Convenient aliases for callers/tests that use a different phrasing.
compute_issue_checksum = issue_checksum
checksum_issue = issue_checksum


def _group_by_issue(source: SourceData) -> dict[str, dict]:
    grouped: dict[str, dict] = {
        issue["id"]: {"issue": issue, "labels": [], "comments": [], "history": []}
        for issue in source.issues
    }
    for label in source.labels:
        issue_id = label.get("issue_id")
        if issue_id in grouped:
            grouped[issue_id]["labels"].append(label)
    for comment in source.comments:
        issue_id = comment.get("issue_id")
        if issue_id in grouped:
            grouped[issue_id]["comments"].append(comment)
    for entry in source.history:
        issue_id = entry.get("issue_id")
        if issue_id in grouped:
            grouped[issue_id]["history"].append(entry)
    return grouped


def issue_checksums(source: SourceData) -> dict[str, str]:
    """Map every issue id to its deterministic checksum."""
    return {
        issue_id: issue_checksum(
            group["issue"], group["labels"], group["comments"], group["history"]
        )
        for issue_id, group in sorted(_group_by_issue(source).items())
    }


def _connect(database_url: str):
    try:
        import psycopg  # type: ignore

        return psycopg.connect(database_url)
    except ImportError:
        try:
            import psycopg2  # type: ignore

            return psycopg2.connect(database_url)
        except ImportError as exc:
            raise RuntimeError(
                "psycopg or psycopg2 is required to apply/verify the Postgres migration"
            ) from exc


def ensure_schema(conn) -> None:
    """Create the Mnemosyne tables/indexes if they do not exist yet."""
    cursor = conn.cursor()
    for statement in POSTGRES_SCHEMA.split(";"):
        if statement.strip():
            cursor.execute(statement)
    conn.commit()


def _cursor_rows(cursor) -> list[dict]:
    rows = cursor.fetchall()
    if not rows:
        return []
    description = getattr(cursor, "description", None)
    if isinstance(rows[0], dict):
        return [dict(row) for row in rows]
    names = [col[0] for col in description] if description else []
    return [dict(zip(names, row)) for row in rows]


def read_postgres_tables(conn) -> dict[str, list[dict]]:
    """Read all six tables from Postgres into canonical row dicts."""
    tables: dict[str, list[dict]] = {}
    cursor = conn.cursor()
    for table in TABLE_NAMES:
        columns = ", ".join(TABLE_COLUMNS[table])
        cursor.execute(f"SELECT {columns} FROM {table}")
        tables[table] = [map_row(table, row) for row in _cursor_rows(cursor)]
    return tables


def _target_source(conn, db_path: str = "postgres") -> SourceData:
    tables = read_postgres_tables(conn)
    return SourceData(
        db_path=db_path,
        issues=tables["issues"],
        comments=tables["issue_comments"],
        history=tables["issue_history"],
        labels=tables["issue_labels"],
        seq=tables["seq"],
        users=tables["users"],
    )


def _execute_many(conn, sql: str, rows: list[tuple]) -> int:
    if not rows:
        return 0
    cursor = conn.cursor()
    executemany = getattr(cursor, "executemany", None)
    written = 0
    for offset in range(0, len(rows), BATCH_SIZE):
        chunk = rows[offset : offset + BATCH_SIZE]
        if callable(executemany):
            executemany(sql, chunk)
        else:
            for params in chunk:
                cursor.execute(sql, params)
        written += len(chunk)
    return written


def postgres_rows(source: SourceData) -> dict[str, list[tuple]]:
    """Map SourceData rows to parameter tuples, setting seq to max identifier."""
    tables = source.tables()
    mapped: dict[str, list[tuple]] = {}
    for table in TABLE_NAMES:
        rows = [map_row(table, row) for row in tables[table]]
        if table == "seq":
            has_seq = any(row["id"] == "issue-seq" for row in rows)
            for row in rows:
                if row["id"] == "issue-seq":
                    row["value"] = source.max_identifier
            if not has_seq:
                rows.append({"id": "issue-seq", "value": source.max_identifier})
        mapped[table] = [tuple(row[col] for col in TABLE_COLUMNS[table]) for row in rows]
    return mapped


def apply_to_postgres(source: SourceData, conn) -> dict[str, int]:
    """Idempotently upsert all six tables; returns written row counts."""
    ensure_schema(conn)
    mapped = postgres_rows(source)
    written: dict[str, int] = {}
    for table in TABLE_NAMES:
        written[table] = _execute_many(conn, UPSERT_SQL[table], mapped[table])
    conn.commit()
    return written


def compare_source_and_target(
    source: SourceData, target: SourceData
) -> dict[str, object]:
    """Compare SQLite source with Postgres target: counts, max id, checksums."""
    source_tables = source.tables()
    target_tables = target.tables()
    results: list[dict[str, object]] = []
    errors: list[str] = []

    for table in TABLE_NAMES:
        expected = len(source_tables[table])
        actual = len(target_tables[table])
        ok = expected == actual
        results.append(
            {
                "table": table,
                "sqlite": expected,
                "postgres": actual,
                "status": "PASS" if ok else "FAIL",
            }
        )
        if not ok:
            errors.append(
                f"{table} count mismatch: sqlite={expected}, postgres={actual}"
            )

    source_max = source.max_identifier
    target_max = target.max_identifier
    max_ok = source_max == target_max
    if not max_ok:
        errors.append(
            f"max identifier mismatch: sqlite=COM-{source_max}, postgres=COM-{target_max}"
        )

    source_sums = issue_checksums(source)
    target_sums = issue_checksums(target)
    checksum_errors: list[str] = []
    for issue_id in sorted(set(source_sums) | set(target_sums)):
        if source_sums.get(issue_id) != target_sums.get(issue_id):
            checksum_errors.append(issue_id)
            errors.append(f"issue {issue_id} checksum mismatch")
    checksum_ok = not checksum_errors

    expected_seq = source.max_identifier
    actual_seq = target.seq_value
    seq_ok = actual_seq == expected_seq
    if not seq_ok:
        errors.append(
            f"seq issue-seq mismatch: expected {expected_seq}, got {actual_seq}"
        )

    return {
        "ok": not errors,
        "tables": results,
        "counts": {row["table"]: (row["sqlite"], row["postgres"]) for row in results},
        "max_identifier": {
            "sqlite": source_max,
            "postgres": target_max,
            "status": "PASS" if max_ok else "FAIL",
        },
        "checksums": {
            "checked": len(source_sums),
            "mismatched": checksum_errors,
            "status": "PASS" if checksum_ok else "FAIL",
        },
        "seq": {
            "expected": expected_seq,
            "actual": actual_seq,
            "status": "PASS" if seq_ok else "FAIL",
        },
        "errors": errors,
    }


def verify_target(source: SourceData, conn) -> dict[str, object]:
    """Compare SQLite against Postgres and raise on any mismatch."""
    target = _target_source(conn, source.db_path)
    result = compare_source_and_target(source, target)
    if not result["ok"]:
        raise MigrationVerificationError("; ".join(result["errors"]))
    return result


def _verification_lines(result: dict[str, object]) -> list[str]:
    lines = ["Verification:"]
    for row in result["tables"]:
        lines.append(
            f"- {row['table']}: {row['status']} "
            f"(sqlite={row['sqlite']}, postgres={row['postgres']})"
        )
    max_id = result["max_identifier"]
    lines.append(
        f"- max identifier: {max_id['status']} "
        f"(COM-{max_id['postgres']})"
    )
    checks = result["checksums"]
    lines.append(
        f"- issue checksums: {checks['status']} ({checks['checked']} issues checked)"
    )
    seq = result["seq"]
    lines.append(
        f"- seq issue-seq: {seq['status']} (expected {seq['expected']}, got {seq['actual']})"
    )
    return lines


def _report(
    source: SourceData,
    *,
    apply: bool,
    before: dict[str, int],
    after: dict[str, int] | None = None,
    verification: dict[str, object] | None = None,
    written: dict[str, int] | None = None,
) -> str:
    lines = [
        "Mnemosyne SQLite → PostgreSQL migration report",
        f"Mode: {'APPLY' if apply else 'DRY-RUN (no writes)'}",
        f"Source: {source.db_path}",
        "",
        f"{'Table':<24}{'Rows':>10}{'After':>10}",
    ]
    for table in TABLE_NAMES:
        after_text = "-" if after is None else str(after.get(table, 0))
        lines.append(f"{table:<24}{before.get(table, 0):>10}{after_text:>10}")
    lines.append(f"{'seq (issue-seq)':<24}{source.seq_value:>10}{('-' if after is None else str(source.max_identifier)):>10}")
    lines.append("")
    if not apply:
        lines.append("Planned counts per table:")
        for table in TABLE_NAMES:
            lines.append(f"- {table}: {before.get(table, 0)}")
        lines.append(DRY_RUN_LINE)
    elif verification is not None:
        if written:
            lines.append(
                "Upserted rows: "
                + ", ".join(f"{table}={written.get(table, 0)}" for table in TABLE_NAMES)
            )
        lines.extend(_verification_lines(verification))
    return "\n".join(lines)


def run_migration(
    *,
    db_path: str | None = None,
    database_url: str | None = None,
    apply: bool = False,
    verify: bool = False,
    conn=None,
) -> dict[str, object]:
    """Run dry-run/apply/verify and print a safe report (never the DB URL)."""
    path = db_path or config.settings.db_path
    source = read_sqlite(path)
    before = source.expected_counts()
    if verify and not apply:
        target_conn = conn if conn is not None else _connect(_database_url(database_url))
        try:
            target = _target_source(target_conn, path)
            result = compare_source_and_target(source, target)
        finally:
            if conn is None:
                target_conn.close()
        report = _report(source, apply=True, before=before, after={
            table: len(target.tables()[table]) for table in TABLE_NAMES
        }, verification=result)
        report = report.replace("Mode: APPLY", "Mode: VERIFY (no writes)")
        # For --verify print PASS/FAIL lines and exit non-zero on mismatch.
        print(report)
        if not result["ok"]:
            raise MigrationVerificationError("; ".join(result["errors"]))
        return {
            "applied": False,
            "verified": bool(result["ok"]),
            "before": before,
            "after": {table: len(target.tables()[table]) for table in TABLE_NAMES},
            "verification": result,
            "report": report,
        }

    if not apply:
        report = _report(source, apply=False, before=before)
        print(report)
        return {
            "applied": False,
            "before": before,
            "after": None,
            "seq": source.seq_value,
            "max_identifier": source.max_identifier,
            "report": report,
        }

    target_conn = conn if conn is not None else _connect(_database_url(database_url))
    try:
        written = apply_to_postgres(source, target_conn)
        target = _target_source(target_conn, path)
        result = compare_source_and_target(source, target)
        if not result["ok"]:
            raise MigrationVerificationError("; ".join(result["errors"]))
        after = {table: len(target.tables()[table]) for table in TABLE_NAMES}
    finally:
        if conn is None:
            target_conn.close()
    report = _report(
        source,
        apply=True,
        before=before,
        after=after,
        verification=result,
        written=written,
    )
    print(report)
    return {
        "applied": True,
        "verified": True,
        "before": before,
        "after": after,
        "seq": source.max_identifier,
        "max_identifier": source.max_identifier,
        "verification": result,
        "written": written,
        "report": report,
    }


def _database_url(value: str | None) -> str:
    url = (
        value
        or os.getenv("MNEMOSYNE_DATABASE_URL")
        or os.getenv("DATABASE_URL")
        or ""
    ).strip()
    if not url:
        raise RuntimeError(
            "database URL is required: pass --database-url or set "
            "MNEMOSYNE_DATABASE_URL / DATABASE_URL"
        )
    return url


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Migrate Mnemosyne SQLite to PostgreSQL (default: dry-run)"
    )
    parser.add_argument(
        "--sqlite",
        "--db",
        dest="sqlite",
        default=None,
        help="SQLite database path (default: MNEMOSYNE_DB_PATH)",
    )
    parser.add_argument(
        "--database-url",
        default=None,
        help="PostgreSQL URL (default: MNEMOSYNE_DATABASE_URL or DATABASE_URL)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print planned counts without writing (default)",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="upsert all rows into Postgres and verify parity",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="compare SQLite and Postgres parity without writing",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.apply and args.dry_run:
        print("error: --apply and --dry-run are mutually exclusive", file=sys.stderr)
        return 2
    try:
        run_migration(
            db_path=args.sqlite,
            database_url=args.database_url,
            apply=bool(args.apply),
            verify=bool(args.verify),
        )
    except (MigrationVerificationError, RuntimeError, Exception) as exc:  # noqa: BLE001
        safe = redact_url(str(exc))
        if isinstance(exc, MigrationVerificationError):
            print(f"VERIFICATION FAILED: {safe}", file=sys.stderr)
        else:
            print(f"MIGRATION FAILED: {safe}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
