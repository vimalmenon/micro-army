"""Single-writer SQLite store on an NFS PVC.

WAL relies on POSIX locks and shared memory that NFS does not fully honour, so
single-writer operation is enforced by deployment topology: one replica,
Recreate strategy, and no HPA. Fall back to journal_mode=DELETE if WAL proves
unsafe on the real mount.
"""

import sqlite3

from config import settings

SCHEMA = """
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
    qa_specs_revision   TEXT
);

CREATE TABLE IF NOT EXISTS issue_comments (
    id TEXT PRIMARY KEY,
    issue_id TEXT NOT NULL,
    author TEXT,
    body TEXT NOT NULL DEFAULT '',
    created_at TEXT,
    FOREIGN KEY(issue_id) REFERENCES issues(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS issue_history (
    id TEXT PRIMARY KEY,
    issue_id TEXT NOT NULL,
    field TEXT NOT NULL,
    old_value TEXT,
    new_value TEXT,
    actor TEXT,
    at TEXT,
    FOREIGN KEY(issue_id) REFERENCES issues(id) ON DELETE CASCADE
);

-- The issue_labels join table is the single source of truth; no labels JSON column.
CREATE TABLE IF NOT EXISTS issue_labels (
    issue_id TEXT NOT NULL,
    label TEXT NOT NULL,
    PRIMARY KEY(issue_id, label),
    FOREIGN KEY(issue_id) REFERENCES issues(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS seq (
    id TEXT PRIMARY KEY,
    value INTEGER NOT NULL
);

INSERT OR IGNORE INTO seq (id, value) VALUES ('issue-seq', 0);

CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    name TEXT,
    email TEXT UNIQUE
);

CREATE INDEX IF NOT EXISTS idx_issues_state ON issues(state);
CREATE INDEX IF NOT EXISTS idx_issues_parent_id ON issues(parent_id);
CREATE INDEX IF NOT EXISTS idx_issue_comments_issue_id ON issue_comments(issue_id);
CREATE INDEX IF NOT EXISTS idx_issue_history_issue_id_at
    ON issue_history(issue_id, at);
CREATE INDEX IF NOT EXISTS idx_issue_labels_label ON issue_labels(label);
CREATE INDEX IF NOT EXISTS idx_issue_labels_issue_id ON issue_labels(issue_id);
CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);
"""


def readyz_ping(db_path: str | None = None) -> None:
    """Probe SQLite on a fresh connection without WAL or schema/lock setup."""
    conn = sqlite3.connect(db_path or settings.db_path, timeout=0.5)
    try:
        conn.execute("PRAGMA busy_timeout=500")
        conn.execute("SELECT 1").fetchone()
    finally:
        conn.close()


def get_connection(db_path: str | None = None) -> sqlite3.Connection:
    """Open and configure a SQLite connection."""
    conn = sqlite3.connect(
        db_path or settings.db_path,
        check_same_thread=False,
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def ensure_created_by_column(conn: sqlite3.Connection) -> None:
    columns = {row[1] for row in conn.execute("PRAGMA table_info(issues)")}
    if "created_by" not in columns:
        conn.execute("ALTER TABLE issues ADD COLUMN created_by TEXT")

    conn.execute("""
        UPDATE issues
        SET created_by = COALESCE((
            SELECT actor FROM issue_history
            WHERE issue_id = issues.id AND field = 'created'
                AND actor IS NOT NULL AND actor != ''
            ORDER BY at ASC LIMIT 1
        ), created_by)
        WHERE created_by IS NULL OR created_by = ''
        """)


def ensure_qa_review_columns(conn: sqlite3.Connection) -> None:
    columns = {row[1] for row in conn.execute("PRAGMA table_info(issues)")}
    for name, definition in {
        "qa_verdict": "TEXT",
        "qa_findings": "TEXT NOT NULL DEFAULT ''",
        "qa_evidence": "TEXT NOT NULL DEFAULT '[]'",
        "qa_reviewed_at": "TEXT",
        "qa_reviewer": "TEXT",
        "qa_submission_token": "TEXT",
        "qa_specs_revision": "TEXT",
    }.items():
        if name not in columns:
            conn.execute(f"ALTER TABLE issues ADD COLUMN {name} {definition}")
    conn.execute(
        "UPDATE issues SET qa_submission_token=lower(hex(randomblob(16))) "
        "WHERE state='In Review' AND qa_submission_token IS NULL"
    )


def ensure_grooming_timestamp_columns(conn: sqlite3.Connection) -> None:
    columns = {row[1] for row in conn.execute("PRAGMA table_info(issues)")}
    for name in ("grooming_started_at", "grooming_completed_at"):
        if name not in columns:
            conn.execute(f"ALTER TABLE issues ADD COLUMN {name} TEXT")


def ensure_paging_index(conn: sqlite3.Connection) -> None:
    """Index the ORDER BY created_at DESC, id DESC paging query.

    Legacy tables created before created_at existed cannot be indexed; skip
    them instead of failing the whole startup.
    """
    columns = {row[1] for row in conn.execute("PRAGMA table_info(issues)")}
    if "created_at" not in columns:
        return
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_issues_created_at_id "
        "ON issues(created_at DESC, id DESC)"
    )


def init_schema(conn: sqlite3.Connection) -> None:
    """Create the database schema."""
    conn.executescript(SCHEMA)
    ensure_created_by_column(conn)
    ensure_qa_review_columns(conn)
    ensure_grooming_timestamp_columns(conn)
    ensure_paging_index(conn)


def init_db(db_path: str | None = None) -> None:
    """Initialize the database schema."""
    conn = get_connection(db_path)
    try:
        init_schema(conn)
        conn.commit()
    finally:
        conn.close()


def table_counts(conn: sqlite3.Connection) -> dict[str, int]:
    """Return row counts for the storage tables."""
    return {
        "issues": conn.execute("SELECT COUNT(*) FROM issues").fetchone()[0],
        "comments": conn.execute("SELECT COUNT(*) FROM issue_comments").fetchone()[0],
        "history": conn.execute("SELECT COUNT(*) FROM issue_history").fetchone()[0],
        "labels": conn.execute("SELECT COUNT(*) FROM issue_labels").fetchone()[0],
    }


def wal_mode(conn: sqlite3.Connection) -> str:
    """Return the active SQLite journal mode."""
    row = conn.execute("PRAGMA journal_mode").fetchone()
    return str(row[0]) if row else ""
