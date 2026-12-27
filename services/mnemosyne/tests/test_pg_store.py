import logging
import os
import re
import sys
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import pg_store
import pytest
from config import Settings

PASSWORD = "sample-secret-password"
DATABASE_URL = f"postgresql://user:{PASSWORD}@example.invalid/mnemosyne"
FALLBACK_URL = "postgres://user@example.invalid/fallback"
COUNT_QUERIES = [
    call("SELECT COUNT(*) FROM issues"),
    call("SELECT COUNT(*) FROM issue_comments"),
    call("SELECT COUNT(*) FROM issue_history"),
    call("SELECT COUNT(*) FROM issue_labels"),
]


class FakeConnectionPool:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self._closed = not kwargs["open"]
        self.open_calls = 0
        self.close_calls = 0
        self.connection_entries = 0
        self.connection_exits = 0
        self.conn = Mock()

    @property
    def closed(self):
        return self._closed

    def open(self):
        self.open_calls += 1
        self._closed = False

    @contextmanager
    def connection(self):
        assert not self.closed
        self.connection_entries += 1
        try:
            yield self.conn
        finally:
            self.connection_exits += 1

    def close(self):
        self.close_calls += 1
        self._closed = True


@pytest.fixture(autouse=True)
def isolated_pool(monkeypatch):
    pg_store.close_pool()
    monkeypatch.setattr(pg_store.settings, "database_url", "")
    monkeypatch.delenv("MNEMOSYNE_DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    yield
    pg_store.close_pool()


@pytest.fixture
def pool_factory(monkeypatch):
    factory = Mock(side_effect=FakeConnectionPool)
    monkeypatch.setitem(
        sys.modules, "psycopg_pool", SimpleNamespace(ConnectionPool=factory)
    )
    return factory


@pytest.fixture
def connection(monkeypatch):
    conn = Mock()

    @contextmanager
    def get_connection():
        yield conn

    monkeypatch.setattr(pg_store, "get_connection", get_connection)
    return conn


def test_schema_ddl():
    schema = pg_store.SCHEMA
    assert pg_store.SCHEMA_SQL == schema
    columns = {
        "issues": (
            "id title description state priority parent_id url created_at created_by "
            "started_at completed_at grooming_started_at grooming_completed_at assignee "
            "linear_id qa_verdict qa_findings qa_evidence qa_reviewed_at qa_reviewer "
            "qa_submission_token qa_specs_revision acceptance_criteria test_notes "
            "ux_reviews"
        ),
        "issue_comments": "id issue_id author body created_at",
        "issue_history": "id issue_id field old_value new_value actor at",
        "issue_labels": "issue_id label",
        "seq": "id value",
        "users": "id name email",
    }
    tables = dict(
        re.findall(r"CREATE TABLE IF NOT EXISTS (\w+) \(\n(.*?)\n\);", schema, re.S)
    )
    assert tables.keys() == columns.keys()
    for table, expected_columns in columns.items():
        assert re.findall(r"^\s+(\w+) (?:TEXT|INTEGER)\b", tables[table], re.M) == (
            expected_columns.split()
        )
    for table in ("issue_comments", "issue_history", "issue_labels"):
        assert (
            "FOREIGN KEY(issue_id) REFERENCES issues(id) ON DELETE CASCADE"
            in tables[table]
        )
    assert "PRIMARY KEY(issue_id, label)" in tables["issue_labels"]

    indexes = dict(
        re.findall(r"CREATE INDEX IF NOT EXISTS (\w+)\s+ON ([^;]+);", schema)
    )
    assert indexes == {
        "idx_issues_state": "issues(state)",
        "idx_issues_parent_id": "issues(parent_id)",
        "idx_issue_comments_issue_id": "issue_comments(issue_id)",
        "idx_issue_history_issue_id_at": "issue_history(issue_id, at)",
        "idx_issue_labels_label": "issue_labels(label)",
        "idx_issue_labels_issue_id": "issue_labels(issue_id)",
        "idx_users_email": "users(email)",
        "idx_issues_created_at_id": "issues(created_at DESC, id DESC)",
    }
    assert (
        "INSERT INTO seq (id, value) VALUES ('issue-seq', 0) ON CONFLICT (id) DO NOTHING;"
        in schema
    )
    assert "INSERT OR IGNORE" not in schema.upper()
    assert "AUTOINCREMENT" not in schema.upper()


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({}, ""),
        ({"DATABASE_URL": f" {FALLBACK_URL} "}, FALLBACK_URL),
        ({"MNEMOSYNE_DATABASE_URL": f" {DATABASE_URL} "}, DATABASE_URL),
        (
            {"MNEMOSYNE_DATABASE_URL": DATABASE_URL, "DATABASE_URL": FALLBACK_URL},
            DATABASE_URL,
        ),
    ],
)
def test_settings(env, expected, caplog):
    with patch.dict(
        os.environ, {**env, "MNEMOSYNE_STORE_BACKEND": "postgres"}, clear=True
    ):
        with caplog.at_level(logging.DEBUG):
            settings = Settings()

    assert settings.store_backend == "postgres"
    assert settings.database_url == expected
    assert PASSWORD not in repr(settings)
    assert PASSWORD not in caplog.text
    assert DATABASE_URL not in caplog.text
    assert FALLBACK_URL not in caplog.text


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (f" {DATABASE_URL} ", f"{DATABASE_URL}?sslmode=require"),
        (
            f"{FALLBACK_URL}?application_name=test&flag=&flag=2",
            f"{FALLBACK_URL}?application_name=test&flag=&flag=2&sslmode=require",
        ),
        (
            f"{DATABASE_URL}?sslmode=verify-full&application_name=test",
            f"{DATABASE_URL}?sslmode=verify-full&application_name=test",
        ),
    ],
)
def test_normalize_database_url(url, expected):
    assert pg_store._normalize_database_url(url) == expected


def test_normalize_blank_database_url():
    with pytest.raises(ValueError, match="^database URL is not configured$"):
        pg_store._normalize_database_url(" \t")


def test_get_database_url_precedence(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f" {FALLBACK_URL} ")
    assert pg_store._get_database_url() == FALLBACK_URL
    monkeypatch.setenv("MNEMOSYNE_DATABASE_URL", f" {DATABASE_URL} ")
    assert pg_store._get_database_url() == DATABASE_URL
    monkeypatch.setattr(pg_store.settings, "database_url", f" {FALLBACK_URL} ")
    assert pg_store._get_database_url() == FALLBACK_URL


def test_get_pool_is_lazy_and_cached(monkeypatch, pool_factory):
    monkeypatch.setattr(pg_store.settings, "database_url", DATABASE_URL)
    pool = pg_store.get_pool()

    assert pool.closed
    assert pg_store.get_pool() is pool
    pool_factory.assert_called_once()
    assert pool.kwargs == {
        "conninfo": f"{DATABASE_URL}?sslmode=require",
        "min_size": 1,
        "max_size": 5,
        "open": False,
    }


def test_get_connection_opens_and_returns_connection(monkeypatch, pool_factory):
    monkeypatch.setattr(pg_store.settings, "database_url", DATABASE_URL)
    pool = pg_store.get_pool()

    for _ in range(2):
        with pg_store.get_connection() as conn:
            assert conn is pool.conn
    assert pool.open_calls == 1
    assert pool.connection_entries == pool.connection_exits == 2


@pytest.mark.parametrize("cleanup", [pg_store.close_pool, pg_store.reset_pool])
def test_pool_cleanup_replaces_cached_pool(monkeypatch, pool_factory, cleanup):
    monkeypatch.setattr(pg_store.settings, "database_url", DATABASE_URL)
    pool = pg_store.get_pool()
    pool.open()

    cleanup()
    cleanup()
    assert pool.closed
    assert pool.close_calls == 1
    assert pg_store.get_pool() is not pool
    assert pool_factory.call_count == 2


def test_missing_database_url_does_not_construct_pool(pool_factory, caplog):
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(
            RuntimeError, match="^MNEMOSYNE_DATABASE_URL or DATABASE_URL is not set$"
        ) as exc:
            pg_store.get_pool()

    pool_factory.assert_not_called()
    assert PASSWORD not in str(exc.value) + caplog.text
    assert DATABASE_URL not in str(exc.value) + caplog.text


def test_pool_construction_failure_does_not_log_url(monkeypatch, pool_factory, caplog):
    monkeypatch.setattr(pg_store.settings, "database_url", DATABASE_URL)
    pool_factory.side_effect = RuntimeError("pool construction failed")

    with caplog.at_level(logging.DEBUG):
        with pytest.raises(RuntimeError, match="^pool construction failed$"):
            pg_store.get_pool()
    assert PASSWORD not in caplog.text
    assert DATABASE_URL not in caplog.text


def test_init_schema_executes_all_statements_before_commit(connection):
    statements = re.findall(r"([^;]+);", pg_store.SCHEMA)
    pg_store.init_schema()

    assert connection.mock_calls == [
        *(call.execute(statement.strip()) for statement in statements),
        call.commit(),
    ]


def test_readyz_ping_fetches_result_after_setting_timeout(connection):
    connection.execute.return_value.fetchone.return_value = (1,)
    pg_store.readyz_ping()

    assert connection.mock_calls == [
        call.execute("SET LOCAL statement_timeout = 1000"),
        call.execute("SELECT 1"),
        call.execute().fetchone(),
    ]


def test_readyz_ping_propagates_database_error(connection):
    error = RuntimeError("database unavailable")
    connection.execute.return_value.fetchone.side_effect = error
    with pytest.raises(RuntimeError) as exc:
        pg_store.readyz_ping()
    assert exc.value is error


@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        (
            [(3,), (5,), (7,), (11,)],
            {"issues": 3, "comments": 5, "history": 7, "labels": 11},
        ),
        (
            [(0,), (None,), None, ("2",)],
            {"issues": 0, "comments": 0, "history": 0, "labels": 2},
        ),
    ],
)
def test_table_counts(connection, rows, expected):
    connection.execute.side_effect = [
        Mock(**{"fetchone.return_value": row}) for row in rows
    ]

    assert pg_store.table_counts() == expected
    assert connection.execute.call_args_list == COUNT_QUERIES


@pytest.mark.skipif(
    not os.getenv("MNEMOSYNE_TEST_DATABASE_URL"),
    reason="MNEMOSYNE_TEST_DATABASE_URL not set",
)
@pytest.mark.skipif(
    bool(os.getenv("CI")), reason="live PostgreSQL smoke test is opt-in"
)
def test_live_postgres_smoke(monkeypatch):
    monkeypatch.setattr(
        pg_store.settings, "database_url", os.environ["MNEMOSYNE_TEST_DATABASE_URL"]
    )
    try:
        pg_store.init_schema()
        pg_store.readyz_ping()
        counts = pg_store.table_counts()
        assert counts.keys() == {"issues", "comments", "history", "labels"}
        assert all(count >= 0 for count in counts.values())
    finally:
        pg_store.close_pool()
