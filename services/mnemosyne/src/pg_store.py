"""Postgres persistence mirroring db.py: connection pool, schema, readyz, counts."""

import logging
import os
import threading
from contextlib import contextmanager
from typing import Any, Iterator
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from config import settings

logger = logging.getLogger(__name__)

POOL_MIN_SIZE = 1
POOL_MAX_SIZE = 5
READYZ_STATEMENT_TIMEOUT_MS = 1000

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

INSERT INTO seq (id, value) VALUES ('issue-seq', 0) ON CONFLICT (id) DO NOTHING;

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
CREATE INDEX IF NOT EXISTS idx_issues_created_at_id ON issues(created_at DESC, id DESC);

ALTER TABLE issues ADD COLUMN IF NOT EXISTS acceptance_criteria TEXT NOT NULL DEFAULT '';
ALTER TABLE issues ADD COLUMN IF NOT EXISTS test_notes TEXT NOT NULL DEFAULT '';
ALTER TABLE issues ADD COLUMN IF NOT EXISTS ux_reviews TEXT NOT NULL DEFAULT '[]';
"""
SCHEMA_SQL = SCHEMA

_POOL: Any | None = None
_POOL_LOCK = threading.Lock()


def _get_database_url() -> str:
    url = (getattr(settings, "database_url", "") or "").strip()
    if not url:
        url = (
            os.getenv("MNEMOSYNE_DATABASE_URL") or os.getenv("DATABASE_URL") or ""
        ).strip()
    if not url:
        raise RuntimeError("MNEMOSYNE_DATABASE_URL or DATABASE_URL is not set")
    return url


def _normalize_database_url(url: str) -> str:
    url = url.strip()
    if not url:
        raise ValueError("database URL is not configured")
    parts = urlsplit(url)
    query = parse_qsl(parts.query, keep_blank_values=True)
    if not any(key == "sslmode" for key, _ in query):
        query.append(("sslmode", "require"))
    return urlunsplit(parts._replace(query=urlencode(query)))


def _create_pool() -> Any:
    from psycopg_pool import ConnectionPool

    return ConnectionPool(
        conninfo=_normalize_database_url(_get_database_url()),
        min_size=POOL_MIN_SIZE,
        max_size=POOL_MAX_SIZE,
        open=False,
    )


def get_pool() -> Any:
    global _POOL
    with _POOL_LOCK:
        if _POOL is None:
            _POOL = _create_pool()
        return _POOL


def close_pool() -> None:
    global _POOL
    with _POOL_LOCK:
        if _POOL is not None:
            _POOL.close()
            _POOL = None


def reset_pool() -> None:
    close_pool()


@contextmanager
def get_connection() -> Iterator[Any]:
    pool = get_pool()
    if getattr(pool, "closed", False):
        pool.open()
    with pool.connection() as conn:
        yield conn


def _schema_statements() -> list[str]:
    return [statement.strip() for statement in SCHEMA.split(";") if statement.strip()]


def init_schema() -> None:
    with get_connection() as conn:
        for statement in _schema_statements():
            conn.execute(statement)
        conn.commit()


def readyz_ping() -> None:
    with get_connection() as conn:
        conn.execute(f"SET LOCAL statement_timeout = {READYZ_STATEMENT_TIMEOUT_MS}")
        conn.execute("SELECT 1").fetchone()


def table_counts() -> dict[str, int]:
    with get_connection() as conn:
        counts = {}
        for key, table in (
            ("issues", "issues"),
            ("comments", "issue_comments"),
            ("history", "issue_history"),
            ("labels", "issue_labels"),
        ):
            row = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
            counts[key] = int(row[0] or 0) if row is not None else 0
        return counts
