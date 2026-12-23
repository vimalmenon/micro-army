"""Tests for the COM-11985 SQLite -> PostgreSQL migration script."""

import importlib.util
import json
import os
import re
import sqlite3
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "migrate_to_postgres.py"


def _load_script():
    spec = importlib.util.spec_from_file_location(
        "mnemosyne_migrate_to_postgres", SCRIPT
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


migrate = _load_script()


@pytest.fixture
def sqlite_db(tmp_path):
    path = str(tmp_path / "mnemosyne.db")
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE issues (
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
            qa_specs_revision TEXT
        );
        CREATE TABLE issue_comments (
            id TEXT PRIMARY KEY,
            issue_id TEXT NOT NULL,
            author TEXT,
            body TEXT NOT NULL DEFAULT '',
            created_at TEXT
        );
        CREATE TABLE issue_history (
            id TEXT PRIMARY KEY,
            issue_id TEXT NOT NULL,
            field TEXT NOT NULL,
            old_value TEXT,
            new_value TEXT,
            actor TEXT,
            at TEXT
        );
        CREATE TABLE issue_labels (
            issue_id TEXT NOT NULL,
            label TEXT NOT NULL,
            PRIMARY KEY (issue_id, label)
        );
        CREATE TABLE seq (id TEXT PRIMARY KEY, value INTEGER NOT NULL);
        CREATE TABLE users (id TEXT PRIMARY KEY, name TEXT, email TEXT UNIQUE);
        """
    )
    conn.execute(
        "INSERT INTO issues (id, title, description, state, priority, parent_id, url, "
        "created_at, created_by, started_at, completed_at, grooming_started_at, "
        "grooming_completed_at, assignee, linear_id, qa_verdict, qa_findings, "
        "qa_evidence, qa_reviewed_at, qa_reviewer, qa_submission_token, qa_specs_revision) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "COM-1",
            "Parent epic",
            "Parent description",
            "In Progress",
            1,
            None,
            "https://example.com/COM-1",
            "2026-12-20T01:00:00+00:00",
            "elara",
            "2026-12-20T01:05:00+00:00",
            None,
            None,
            None,
            "vimal",
            "lin-1",
            None,
            "",
            "[]",
            None,
            None,
            "tok-1",
            "rev-1",
        ),
    )
    conn.execute(
        "INSERT INTO issues (id, title, description, state, priority, parent_id, "
        "created_at, created_by, qa_verdict, qa_findings, qa_evidence, qa_reviewed_at, qa_reviewer) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "COM-2",
            "Child story",
            "Child description",
            "Done",
            2,
            "COM-1",
            "2026-12-20T02:00:00+00:00",
            "apollo",
            "pass",
            "looks good",
            json.dumps(["https://ci.example.com/run/1"]),
            "2026-12-20T03:00:00+00:00",
            "quality-analyst",
        ),
    )
    conn.executemany(
        "INSERT INTO issue_labels (issue_id, label) VALUES (?, ?)",
        [("COM-1", "epic"), ("COM-2", "bug"), ("COM-2", "profile:story")],
    )
    conn.executemany(
        "INSERT INTO issue_comments (id, issue_id, author, body, created_at) VALUES (?, ?, ?, ?, ?)",
        [
            ("COM-1#c1", "COM-1", "elara", "first", "2026-12-20T01:10:00+00:00"),
            ("COM-2#c1", "COM-2", "hermes", "second", "2026-12-20T02:10:00+00:00"),
        ],
    )
    conn.executemany(
        "INSERT INTO issue_history (id, issue_id, field, old_value, new_value, actor, at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            ("COM-1#h1", "COM-1", "created", None, "Parent epic", "elara", "2026-12-20T01:00:00+00:00"),
            ("COM-1#h2", "COM-1", "state", "Backlog", "In Progress", "elara", "2026-12-20T01:05:00+00:00"),
            ("COM-2#h1", "COM-2", "created", None, "Child story", "apollo", "2026-12-20T02:00:00+00:00"),
        ],
    )
    conn.execute("INSERT INTO seq (id, value) VALUES ('issue-seq', 2)")
    conn.execute(
        "INSERT INTO users (id, name, email) VALUES (?, ?, ?)",
        ("u1", "Elara", "elara@completeautomate.com"),
    )
    conn.commit()
    conn.close()
    return path


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self.description = None
        self._rows = []

    def execute(self, sql, params=None):
        text = " ".join(sql.split())
        if text.upper().startswith("CREATE "):
            return
        match = re.match(r"SELECT (.+) FROM (\w+)", text, re.I)
        if match:
            cols = [col.strip() for col in match.group(1).split(",")]
            table = match.group(2)
            self.description = [(col,) for col in cols]
            rows = []
            for row in self.conn.tables.get(table, {}).values():
                rows.append(tuple(row.get(col) for col in cols))
            self._rows = rows
            return
        insert = re.match(
            r"INSERT INTO (\w+) \(([^)]+)\) VALUES \(([^)]*)\) ON CONFLICT \(([^)]+)\)",
            text,
            re.I,
        )
        if insert:
            table = insert.group(1)
            cols = [col.strip() for col in insert.group(2).split(",")]
            conflict = [col.strip() for col in insert.group(4).split(",")]
            row = dict(zip(cols, params))
            key = tuple(row.get(col) for col in conflict)
            self.conn.tables.setdefault(table, {})[key] = row
            self.conn.executed.append((table, row))
            return
        raise AssertionError(f"unsupported SQL in fake postgres: {text}")

    def executemany(self, sql, rows):
        for params in rows:
            self.execute(sql, params)

    def fetchall(self):
        return list(self._rows)


class FakePgConnection:
    def __init__(self):
        self.tables = {}
        self.executed = []
        self.commits = 0

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        self.commits += 1

    def close(self):
        pass


def test_parser_defaults_and_flags():
    parser = migrate.build_parser()
    defaults = parser.parse_args([])
    assert defaults.apply is False
    assert defaults.verify is False
    assert defaults.sqlite is None
    assert defaults.database_url is None
    assert parser.parse_args(["--dry-run"]).dry_run is True
    assert parser.parse_args(["--apply"]).apply is True
    assert parser.parse_args(["--verify"]).verify is True
    parsed = parser.parse_args(
        ["--sqlite", "/tmp/x.db", "--database-url", "postgresql://u:p@h/db"]
    )
    assert parsed.sqlite == "/tmp/x.db"
    assert parsed.database_url == "postgresql://u:p@h/db"


def test_issue_checksum_is_order_independent_and_detects_changes():
    issue = {
        "id": "COM-1",
        "title": "Parent",
        "state": "In Progress",
        "qa_evidence": "[]",
    }
    labels_a = [{"issue_id": "COM-1", "label": "b"}, {"issue_id": "COM-1", "label": "a"}]
    labels_b = list(reversed(labels_a))
    comments_a = [
        {"id": "c1", "issue_id": "COM-1", "body": "one", "created_at": "t1"},
        {"id": "c2", "issue_id": "COM-1", "body": "two", "created_at": "t2"},
    ]
    history_a = [
        {"id": "h1", "issue_id": "COM-1", "field": "state", "new_value": "Done"}
    ]
    first = migrate.issue_checksum(issue, labels_a, comments_a, history_a)
    assert len(first) == 64
    assert first == migrate.issue_checksum(issue, labels_b, list(reversed(comments_a)), history_a)
    assert first == migrate.compute_issue_checksum(issue, labels_a, comments_a, history_a)
    assert first != migrate.issue_checksum({**issue, "title": "Changed"}, labels_a, comments_a, history_a)
    assert first != migrate.issue_checksum(issue, labels_a, comments_a, [])
    # qa_evidence strings and parsed JSON compare canonically.
    assert migrate.issue_checksum({**issue, "qa_evidence": ["x"]}) == migrate.issue_checksum(
        {**issue, "qa_evidence": '["x"]'}
    )


def test_row_mapping_preserves_fields_and_fills_missing_columns():
    row = {"id": "COM-9", "title": "T", "state": "Ready"}
    mapped = migrate.map_issue_row(row)
    assert mapped["id"] == "COM-9"
    assert mapped["title"] == "T"
    assert mapped["state"] == "Ready"
    assert mapped["description"] == ""
    assert mapped["qa_findings"] == ""
    assert mapped["qa_evidence"] == "[]"
    assert mapped["qa_verdict"] is None
    assert list(mapped) == list(migrate.ISSUE_COLUMNS)

    assert migrate.map_row(
        "issue_comments",
        {"id": "c1", "issue_id": "COM-9", "author": "a", "body": "b", "created_at": "t"},
    ) == {"id": "c1", "issue_id": "COM-9", "author": "a", "body": "b", "created_at": "t"}
    assert migrate.map_row(
        "issue_history",
        {"id": "h1", "issue_id": "COM-9", "field": "state", "old_value": "A", "new_value": "B", "actor": "a", "at": "t"},
    ) == {
        "id": "h1",
        "issue_id": "COM-9",
        "field": "state",
        "old_value": "A",
        "new_value": "B",
        "actor": "a",
        "at": "t",
    }
    assert migrate.map_row("issue_labels", {"issue_id": "COM-9", "label": "bug"}) == {
        "issue_id": "COM-9",
        "label": "bug",
    }
    assert migrate.map_row("seq", {"id": "issue-seq", "value": "12"}) == {
        "id": "issue-seq",
        "value": 12,
    }
    assert migrate.map_row("users", {"id": "u1", "name": "A", "email": "e"}) == {
        "id": "u1",
        "name": "A",
        "email": "e",
    }


def test_read_sqlite_preserves_ids_timestamps_and_counts(sqlite_db):
    source = migrate.read_sqlite(sqlite_db)
    assert source.expected_counts() == {
        "issues": 2,
        "issue_comments": 2,
        "issue_history": 3,
        "issue_labels": 3,
        "seq": 1,
        "users": 1,
    }
    assert [issue["id"] for issue in source.issues] == ["COM-1", "COM-2"]
    assert source.issues[0]["created_at"] == "2026-12-20T01:00:00+00:00"
    assert source.issues[1]["qa_evidence"] == json.dumps(["https://ci.example.com/run/1"])
    assert source.comments[0]["created_at"] == "2026-12-20T01:10:00+00:00"
    assert source.history[0]["at"] == "2026-12-20T01:00:00+00:00"
    assert source.max_identifier == 2
    assert source.seq_value == 2


def test_upsert_sql_is_idempotent_for_all_six_tables():
    assert set(migrate.UPSERT_SQL) == set(migrate.TABLE_NAMES)
    for table, sql in migrate.UPSERT_SQL.items():
        assert sql.startswith(f"INSERT INTO {table} (")
        assert "ON CONFLICT (" in sql
        assert "%s" in sql
    assert "ON CONFLICT (id) DO UPDATE SET title = EXCLUDED.title" in migrate.UPSERT_SQL["issues"]
    assert "ON CONFLICT (issue_id, label) DO NOTHING" in migrate.UPSERT_SQL["issue_labels"]
    custom = migrate.build_upsert_sql("users", ["id", "name"], ["id"])
    assert custom == "INSERT INTO users (id, name) VALUES (%s, %s) ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name"


def test_dry_run_prints_planned_counts_and_never_prints_database_url(sqlite_db, capsys, monkeypatch):
    secret = "supersecret-password"
    monkeypatch.setenv("MNEMOSYNE_DATABASE_URL", f"postgresql://mnemosyne:{secret}@vmpi05/mnemosyne")
    assert migrate.main(["--sqlite", sqlite_db, "--dry-run"]) == 0
    output = capsys.readouterr()
    assert "Mode: DRY-RUN (no writes)" in output.out
    assert "Dry run — no changes written" in output.out
    for table in migrate.TABLE_NAMES:
        assert table in output.out
    assert "issues: 2" in output.out
    assert "issue_comments: 2" in output.out
    assert "issue_history: 3" in output.out
    assert "issue_labels: 3" in output.out
    assert "users: 1" in output.out
    assert secret not in output.out
    assert secret not in output.err
    assert "postgresql://" not in output.out
    assert migrate.redact_url(f"postgresql://u:{secret}@h/db") == "postgresql://u:***@h/db"
    assert secret not in migrate.redact_url(f"postgresql://u:{secret}@h/db")


def test_apply_then_verify_is_idempotent_and_checks_parity(sqlite_db, capsys):
    conn = FakePgConnection()
    first = migrate.run_migration(db_path=sqlite_db, apply=True, conn=conn)
    assert first["applied"] is True
    assert first["verified"] is True
    assert first["after"] == first["before"] == {
        "issues": 2,
        "issue_comments": 2,
        "issue_history": 3,
        "issue_labels": 3,
        "seq": 1,
        "users": 1,
    }
    output = capsys.readouterr().out
    for table in migrate.TABLE_NAMES:
        assert f"- {table}: PASS" in output
    assert "- max identifier: PASS (COM-2)" in output
    assert "- issue checksums: PASS (2 issues checked)" in output
    assert "- seq issue-seq: PASS (expected 2, got 2)" in output

    counts_after_first = {table: len(rows) for table, rows in conn.tables.items()}
    second = migrate.run_migration(db_path=sqlite_db, apply=True, conn=conn)
    assert second["after"] == first["after"]
    assert {table: len(rows) for table, rows in conn.tables.items()} == counts_after_first
    seq_row = conn.tables["seq"][("issue-seq",)]
    assert seq_row["value"] == 2

    verified = migrate.run_migration(db_path=sqlite_db, verify=True, conn=conn)
    assert verified["verified"] is True
    assert verified["applied"] is False
    assert "Mode: VERIFY" in capsys.readouterr().out


def test_verify_detects_tampered_issue_and_reports_fail(sqlite_db, capsys):
    conn = FakePgConnection()
    migrate.run_migration(db_path=sqlite_db, apply=True, conn=conn)
    tampered = conn.tables["issues"][("COM-1",)]
    tampered["title"] = "Tampered"
    with pytest.raises(migrate.MigrationVerificationError, match="COM-1 checksum mismatch"):
        migrate.verify_target(migrate.read_sqlite(sqlite_db), conn)
    result = migrate.compare_source_and_target(
        migrate.read_sqlite(sqlite_db), migrate._target_source(conn)
    )
    assert result["ok"] is False
    assert result["checksums"]["status"] == "FAIL"
    assert result["checksums"]["mismatched"] == ["COM-1"]
    lines = migrate._verification_lines(result)
    assert any(line.startswith("- issues: PASS") for line in lines)
    assert any(line.startswith("- issue checksums: FAIL") for line in lines)


def test_verify_detects_wrong_seq_and_missing_row(sqlite_db):
    conn = FakePgConnection()
    migrate.run_migration(db_path=sqlite_db, apply=True, conn=conn)
    conn.tables["seq"][("issue-seq",)]["value"] = 99
    result = migrate.compare_source_and_target(
        migrate.read_sqlite(sqlite_db), migrate._target_source(conn)
    )
    assert result["ok"] is False
    assert result["seq"]["status"] == "FAIL"
    conn.tables["users"].clear()
    result = migrate.compare_source_and_target(
        migrate.read_sqlite(sqlite_db), migrate._target_source(conn)
    )
    assert result["ok"] is False
    users = next(row for row in result["tables"] if row["table"] == "users")
    assert users["status"] == "FAIL"


def test_verify_cli_returns_nonzero_on_mismatch(sqlite_db, monkeypatch, capsys):
    conn = FakePgConnection()
    migrate.run_migration(db_path=sqlite_db, apply=True, conn=conn)
    conn.tables["users"].clear()
    monkeypatch.setattr(migrate, "_connect", lambda url: conn)
    exit_code = migrate.main(
        ["--sqlite", sqlite_db, "--verify", "--database-url", "postgresql://u:secret@h/db"]
    )
    captured = capsys.readouterr()
    assert exit_code == 1
    assert "FAIL" in captured.out
    assert "VERIFICATION FAILED" in captured.err
    assert "secret" not in captured.err


def test_apply_and_dry_run_are_mutually_exclusive(sqlite_db, capsys):
    assert migrate.main(["--sqlite", sqlite_db, "--apply", "--dry-run"]) == 2
    assert "mutually exclusive" in capsys.readouterr().err


@pytest.mark.skipif(
    not os.getenv("MNEMOSYNE_TEST_DATABASE_URL"),
    reason="set MNEMOSYNE_TEST_DATABASE_URL to run live Postgres migration test",
)
def test_live_apply_verify_and_reapply(sqlite_db, capsys):
    pytest.importorskip("psycopg")
    url = os.environ["MNEMOSYNE_TEST_DATABASE_URL"]
    first = migrate.run_migration(db_path=sqlite_db, database_url=url, apply=True)
    assert first["verified"] is True
    second = migrate.run_migration(db_path=sqlite_db, database_url=url, apply=True)
    assert second["after"] == first["after"]
    verified = migrate.run_migration(db_path=sqlite_db, database_url=url, verify=True)
    assert verified["verified"] is True
    output = capsys.readouterr().out
    for table in migrate.TABLE_NAMES:
        assert f"- {table}: PASS" in output
