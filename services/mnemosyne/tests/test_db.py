import os
import sqlite3
from contextlib import closing

from db import get_connection, init_db, init_schema, table_counts, wal_mode


def _assert_nullable_grooming_columns(conn: sqlite3.Connection) -> None:
    columns = {row["name"]: row for row in conn.execute("PRAGMA table_info(issues)")}
    for name in ("grooming_started_at", "grooming_completed_at"):
        assert columns[name]["type"] == "TEXT"
        assert columns[name]["notnull"] == 0
        assert columns[name]["dflt_value"] is None


class TestDatabase:
    def test_init_db_creates_tables_and_is_idempotent(self, sqlite_db_path: str):
        init_db(sqlite_db_path)
        init_db(sqlite_db_path)

        conn = get_connection(sqlite_db_path)
        try:
            tables = {
                row["name"]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master "
                    "WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
                )
            }
        finally:
            conn.close()

        assert tables == {
            "issues",
            "issue_comments",
            "issue_history",
            "issue_labels",
            "seq",
            "users",
        }

    def test_fresh_grooming_timestamp_columns_are_idempotent(self, sqlite_db_path: str):
        init_db(sqlite_db_path)

        with closing(get_connection(sqlite_db_path)) as conn:
            _assert_nullable_grooming_columns(conn)
            columns = conn.execute("PRAGMA table_info(issues)").fetchall()

            init_db(sqlite_db_path)

            assert conn.execute("PRAGMA table_info(issues)").fetchall() == columns

    def test_legacy_grooming_timestamp_migration_preserves_values(
        self, sqlite_db_path: str
    ):
        with closing(get_connection(sqlite_db_path)) as conn:
            conn.executescript("""
                CREATE TABLE issues (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    state TEXT NOT NULL DEFAULT 'Backlog',
                    parent_id TEXT,
                    created_at TEXT,
                    started_at TEXT,
                    completed_at TEXT
                );
                INSERT INTO issues (id, title, created_at, started_at, completed_at)
                VALUES ('COM-1', 'Legacy issue', '2026-01-01', '2026-01-02', '2026-01-03');
                """)
            select_timestamps = (
                "SELECT grooming_started_at, grooming_completed_at "
                "FROM issues WHERE id = 'COM-1'"
            )

            init_db(sqlite_db_path)
            _assert_nullable_grooming_columns(conn)
            assert tuple(conn.execute(select_timestamps).fetchone()) == (None, None)

            init_db(sqlite_db_path)
            assert tuple(conn.execute(select_timestamps).fetchone()) == (None, None)

            timestamps = ("2026-01-04T10:00:00Z", "2026-01-04T11:00:00Z")
            conn.execute(
                "UPDATE issues SET grooming_started_at = ?, grooming_completed_at = ? "
                "WHERE id = 'COM-1'",
                timestamps,
            )
            conn.commit()

            init_db(sqlite_db_path)
            assert tuple(conn.execute(select_timestamps).fetchone()) == timestamps

    def test_get_connection_uses_wal_and_row_factory(self, sqlite_db_path: str):
        conn = get_connection(sqlite_db_path)
        try:
            init_schema(conn)
            conn.commit()

            assert wal_mode(conn) == "wal"

            conn.execute(
                "INSERT INTO issues (id, title) VALUES (?, ?)",
                ("COM-1", "Example issue"),
            )
            row = conn.execute("SELECT id FROM issues").fetchone()
            assert isinstance(row, sqlite3.Row)
            assert row["id"] == "COM-1"
        finally:
            conn.close()

    def test_wal_is_persisted_for_later_connections(self, sqlite_db_path: str):
        init_db(sqlite_db_path)

        # get_connection only runs PRAGMA journal_mode=WAL on the first
        # connection per path; the mode itself is stored in the file header.
        with closing(get_connection(sqlite_db_path)) as conn:
            assert wal_mode(conn) == "wal"

        raw = sqlite3.connect(sqlite_db_path)
        try:
            assert raw.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        finally:
            raw.close()

        # a different file gets its own first connection and is switched too
        other = sqlite_db_path + ".other"
        with closing(get_connection(other)) as conn2:
            assert wal_mode(conn2) == "wal"
        os.remove(other)

    def test_table_counts_empty(self, sqlite_db_path: str):
        init_db(sqlite_db_path)

        conn = get_connection(sqlite_db_path)
        try:
            assert table_counts(conn) == {
                "issues": 0,
                "comments": 0,
                "history": 0,
                "labels": 0,
            }
        finally:
            conn.close()

    def test_crud_round_trip(self, sqlite_db_path: str):
        init_db(sqlite_db_path)

        conn = get_connection(sqlite_db_path)
        try:
            conn.execute(
                "INSERT INTO issues (id, title, state) VALUES (?, ?, ?)",
                ("COM-1", "Fix button", "Backlog"),
            )
            conn.execute(
                "INSERT INTO issue_comments (id, issue_id, body) VALUES (?, ?, ?)",
                ("comment-1", "COM-1", "Needs review"),
            )
            conn.execute(
                "INSERT INTO issue_history "
                "(id, issue_id, field, old_value, new_value) "
                "VALUES (?, ?, ?, ?, ?)",
                ("history-1", "COM-1", "state", "Todo", "Backlog"),
            )
            conn.execute(
                "INSERT INTO issue_labels (issue_id, label) VALUES (?, ?)",
                ("COM-1", "ui"),
            )
            conn.commit()

            assert table_counts(conn) == {
                "issues": 1,
                "comments": 1,
                "history": 1,
                "labels": 1,
            }
            assert (
                conn.execute(
                    "SELECT id, title, state FROM issues WHERE id = 'COM-1'"
                ).fetchone()["title"]
                == "Fix button"
            )
            assert (
                conn.execute(
                    "SELECT issue_id, body FROM issue_comments WHERE id = 'comment-1'"
                ).fetchone()["body"]
                == "Needs review"
            )
            assert (
                conn.execute(
                    "SELECT field, old_value, new_value "
                    "FROM issue_history WHERE id = 'history-1'"
                ).fetchone()["new_value"]
                == "Backlog"
            )
            assert (
                conn.execute("SELECT issue_id, label FROM issue_labels").fetchone()[
                    "label"
                ]
                == "ui"
            )
        finally:
            conn.close()

    def test_foreign_keys_cascade_on_issue_delete(self, sqlite_db_path: str):
        init_db(sqlite_db_path)

        conn = get_connection(sqlite_db_path)
        try:
            assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1

            conn.execute(
                "INSERT INTO issues (id, title) VALUES (?, ?)",
                ("COM-1", "Fix button"),
            )
            conn.execute(
                "INSERT INTO issue_comments (id, issue_id, body) VALUES (?, ?, ?)",
                ("comment-1", "COM-1", "Needs review"),
            )
            conn.execute(
                "INSERT INTO issue_history (id, issue_id, field) VALUES (?, ?, ?)",
                ("history-1", "COM-1", "state"),
            )
            conn.execute(
                "INSERT INTO issue_labels (issue_id, label) VALUES (?, ?)",
                ("COM-1", "ui"),
            )
            conn.commit()

            conn.execute("DELETE FROM issues WHERE id = ?", ("COM-1",))
            conn.commit()

            assert table_counts(conn) == {
                "issues": 0,
                "comments": 0,
                "history": 0,
                "labels": 0,
            }
        finally:
            conn.close()
