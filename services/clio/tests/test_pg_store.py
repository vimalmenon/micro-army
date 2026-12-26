"""Tests for the PostgreSQL-backed clio KV store (COM-26)."""

import json
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from botocore.exceptions import ClientError

import config
import pg_store
from pg_store import (
    PgStore,
    PgStoreError,
    compile_condition_sql,
    evaluate_condition,
    parse_expression,
    parse_update_expression,
)


class FakeCursor:
    def __init__(self, one_rows=None, all_rows=None):
        self.calls = []
        self._one = list(one_rows or [])
        self._all = list(all_rows or [])

    def execute(self, sql, params=None):
        self.calls.append((" ".join(sql.split()), params))

    def fetchone(self):
        return self._one.pop(0) if self._one else None

    def fetchall(self):
        return list(self._all)


class FakeConn:
    def __init__(self, cursor=None):
        self._cursor = cursor or FakeCursor()
        self.committed = 0
        self.rolled_back = 0
        self.closed = 0

    def cursor(self):
        return self._cursor

    def commit(self):
        self.committed += 1

    def rollback(self):
        self.rolled_back += 1

    def close(self):
        self.closed += 1


def fake_driver(connections):
    """Create a fake psycopg module returning queued connections."""
    queue = list(connections)

    def connect(url):
        return queue.pop(0)

    return SimpleNamespace(connect=connect)


@pytest.fixture
def store(monkeypatch):
    s = PgStore(database_url="postgresql://u:p@host/db", table_name="vimal")
    s._initialized_tables.add("vimal")
    return s


class TestConfig:
    def test_default_backend_is_dynamo(self, monkeypatch):
        for key in ("CLIO_BACKEND", "CLIO_STORE_BACKEND", "STORE_BACKEND", "KV_BACKEND"):
            monkeypatch.delenv(key, raising=False)
        assert config.Settings().store_backend == "dynamo"
        assert config.Settings().backend == "dynamo"

    def test_backend_env_override(self, monkeypatch):
        monkeypatch.setenv("CLIO_BACKEND", "postgres")
        assert config.Settings().store_backend == "postgres"

    def test_backend_alias_env(self, monkeypatch):
        monkeypatch.setenv("KV_BACKEND", "postgresql")
        assert config.Settings().store_backend == "postgresql"

    def test_database_url_env(self, monkeypatch):
        monkeypatch.setenv("CLIO_DATABASE_URL", "postgresql://u:p@host/clio")
        settings = config.Settings()
        assert settings.database_url == "postgresql://u:p@host/clio"
        assert settings.postgres_url == "postgresql://u:p@host/clio"


class TestConnectionHelpers:
    def test_resolve_url_prefers_argument(self, store):
        assert store._resolve_url() == "postgresql://u:p@host/db"

    def test_resolve_url_from_env(self, monkeypatch):
        monkeypatch.setenv("CLIO_DATABASE_URL", "postgresql://env@host/db")
        s = PgStore(database_url="")
        assert s._resolve_url() == "postgresql://env@host/db"

    def test_resolve_url_missing_raises(self, monkeypatch, tmp_path):
        for key in ("CLIO_DATABASE_URL", "DATABASE_URL", "CLIO_POSTGRES_URL", "POSTGRES_URL"):
            monkeypatch.delenv(key, raising=False)
        s = PgStore(database_url="")
        with patch.object(config, "settings", config.Settings(database_url="")):
            with pytest.raises(PgStoreError, match="PostgreSQL URL is required"):
                s._resolve_url()

    def test_connection_commits_and_closes(self, monkeypatch, store):
        conn = FakeConn()
        monkeypatch.setattr(pg_store, "psycopg", fake_driver([conn]))
        with store._connection() as yielded:
            assert yielded is conn
        assert conn.committed == 1
        assert conn.closed == 1

    def test_connection_rolls_back_on_error(self, monkeypatch, store):
        conn = FakeConn()
        monkeypatch.setattr(pg_store, "psycopg", fake_driver([conn]))
        with pytest.raises(RuntimeError):
            with store._connection():
                raise RuntimeError("boom")
        assert conn.rolled_back == 1
        assert conn.closed == 1

    def test_connection_without_driver_raises(self, monkeypatch, store):
        monkeypatch.setattr(pg_store, "psycopg", None)
        with pytest.raises(PgStoreError, match="psycopg is required"):
            with store._connection():
                pass

    def test_resolve_table_rejects_invalid_name(self, store):
        with pytest.raises(PgStoreError, match="Invalid table name"):
            store._resolve_table("bad; drop table x")


class TestEnsureTable:
    def test_creates_table_once(self, monkeypatch):
        s = PgStore(database_url="postgresql://u:p@host/db", table_name="vimal")
        cursor = FakeCursor()
        conn = FakeConn(cursor)
        monkeypatch.setattr(pg_store, "psycopg", fake_driver([conn]))
        assert s.ensure_table() == "vimal"
        assert s.ensure_table() == "vimal"  # cached, no second connection
        assert "CREATE TABLE IF NOT EXISTS vimal" in cursor.calls[0][0]


class TestCrud:
    def test_get_item_returns_item(self, monkeypatch, store):
        cursor = FakeCursor(one_rows=[("user", "u1", {"name": "Alice"})])
        monkeypatch.setattr(pg_store, "psycopg", fake_driver([FakeConn(cursor)]))
        item = store.get_item("vimal", {"app": "user", "id": "u1"})
        assert item == {"app": "user", "id": "u1", "name": "Alice"}
        sql, params = cursor.calls[0]
        assert "SELECT app, id, data FROM vimal WHERE app = %s AND id = %s" in sql
        assert params == ["user", "u1"]

    def test_get_item_without_id_returns_first(self, monkeypatch, store):
        cursor = FakeCursor(one_rows=[("user", "u1", json.dumps({"name": "A"}))])
        monkeypatch.setattr(pg_store, "psycopg", fake_driver([FakeConn(cursor)]))
        assert store.get_item("vimal", {"app": "user"})["name"] == "A"
        assert "AND id" not in cursor.calls[0][0]

    def test_get_item_missing_returns_none(self, monkeypatch, store):
        monkeypatch.setattr(
            pg_store, "psycopg", fake_driver([FakeConn(FakeCursor(one_rows=[None]))])
        )
        assert store.get_item("vimal", {"app": "user", "id": "nope"}) is None

    def test_get_item_requires_app(self, store):
        with pytest.raises(ValueError, match="app"):
            store.get_item("vimal", {"id": "u1"})

    def test_put_item_requires_key_fields(self, store):
        with pytest.raises(ValueError, match="app.*id"):
            store.put_item("vimal", {"app": "user"})

    def test_put_item_upserts(self, monkeypatch, store):
        cursor = FakeCursor(
            one_rows=[("message", "m1", {"body": "hello"})]
        )
        monkeypatch.setattr(pg_store, "psycopg", fake_driver([FakeConn(cursor)]))
        item = {"app": "message", "id": "m1", "body": "hello"}
        saved = store.put_item("vimal", item)
        assert saved == {"app": "message", "id": "m1", "body": "hello"}
        sql, params = cursor.calls[0]
        assert "INSERT INTO vimal" in sql and "ON CONFLICT (app, id) DO UPDATE" in sql
        assert params[0] == "message" and params[1] == "m1"
        assert json.loads(params[2]) == {"body": "hello"}

    def test_delete_item_by_id(self, monkeypatch, store):
        cursor = FakeCursor()
        monkeypatch.setattr(pg_store, "psycopg", fake_driver([FakeConn(cursor)]))
        assert store.delete_item("vimal", {"app": "message", "id": "m1"}) is True
        sql, params = cursor.calls[0]
        assert sql.startswith("DELETE FROM vimal WHERE app = %s AND id = %s")
        assert params == ["message", "m1"]

    def test_delete_item_without_id_deletes_partition(self, monkeypatch, store):
        cursor = FakeCursor()
        monkeypatch.setattr(pg_store, "psycopg", fake_driver([FakeConn(cursor)]))
        assert store.delete_item("vimal", {"app": "message"}) is True
        assert cursor.calls[0][0] == "DELETE FROM vimal WHERE app = %s"
        assert cursor.calls[0][1] == ["message"]

    def test_delete_requires_app(self, store):
        with pytest.raises(ValueError, match="app"):
            store.delete_item("vimal", {"id": "x"})

    def test_update_item_applies_set(self, monkeypatch, store):
        cursor = FakeCursor(
            one_rows=[
                ("message", "m1", {"count": 1}),
                ("message", "m1", {"count": 1, "state": "Done"}),
            ]
        )
        monkeypatch.setattr(pg_store, "psycopg", fake_driver([FakeConn(cursor)]))
        result = store.update_item(
            "vimal",
            {"app": "message", "id": "m1"},
            "SET #s = :state",
            {":state": "Done"},
            expression_attr_names={"#s": "state"},
        )
        assert result == {"app": "message", "id": "m1", "count": 1, "state": "Done"}
        assert len(cursor.calls) == 2
        select_sql, select_params = cursor.calls[0]
        assert "SELECT app, id, data FROM vimal" in select_sql
        assert select_params == ["message", "m1"]
        insert_params = cursor.calls[1][1]
        assert json.loads(insert_params[2]) == {"count": 1, "state": "Done"}

    def test_update_item_creates_missing_row(self, monkeypatch, store):
        cursor = FakeCursor(
            one_rows=[
                None,
                (
                    "message",
                    "new",
                    {
                        "acceptance_criteria": "done",
                        "updated_at": "2026-12-25T00:00:00+00:00",
                    },
                ),
            ]
        )
        monkeypatch.setattr(pg_store, "psycopg", fake_driver([FakeConn(cursor)]))
        result = store.update_item(
            "vimal",
            {"app": "message", "id": "new"},
            "SET acceptance_criteria = :criteria, updated_at = :updated_at",
            {":criteria": "done", ":updated_at": "2026-12-25T00:00:00+00:00"},
        )
        assert result["acceptance_criteria"] == "done"
        assert result["updated_at"] == "2026-12-25T00:00:00+00:00"

    def test_update_item_remove_and_add(self, monkeypatch, store):
        cursor = FakeCursor(
            one_rows=[
                ("message", "m1", {"count": 2, "old": "x"}),
                ("message", "m1", {"count": 3}),
            ]
        )
        monkeypatch.setattr(pg_store, "psycopg", fake_driver([FakeConn(cursor)]))
        result = store.update_item(
            "vimal",
            {"app": "message", "id": "m1"},
            "ADD #c :one REMOVE #o",
            {":one": 1},
            expression_attr_names={"#c": "count", "#o": "old"},
        )
        assert result == {"app": "message", "id": "m1", "count": 3}

    def test_update_item_condition_failure_raises_client_error(self, monkeypatch, store):
        cursor = FakeCursor(one_rows=[("message", "m1", {"state": "In Progress"})])
        monkeypatch.setattr(pg_store, "psycopg", fake_driver([FakeConn(cursor)]))
        with pytest.raises(ClientError) as exc_info:
            store.update_item(
                "vimal",
                {"app": "message", "id": "m1"},
                "SET state = :state",
                {":state": "Done", ":expected": "Backlog"},
                condition_expression="#s = :expected",
                expression_attr_names={"#s": "state"},
            )
        assert (
            exc_info.value.response["Error"]["Code"]
            == "ConditionalCheckFailedException"
        )

    def test_update_item_condition_success(self, monkeypatch, store):
        cursor = FakeCursor(
            one_rows=[
                ("message", "m1", {"state": "Backlog"}),
                ("message", "m1", {"state": "Done"}),
            ]
        )
        monkeypatch.setattr(pg_store, "psycopg", fake_driver([FakeConn(cursor)]))
        result = store.update_item(
            "vimal",
            {"app": "message", "id": "m1"},
            "SET state = :state",
            {":state": "Done", ":expected": "Backlog"},
            condition_expression="state = :expected",
        )
        assert result["state"] == "Done"

    def test_update_item_return_values_none(self, monkeypatch, store):
        cursor = FakeCursor(
            one_rows=[("message", "m1", {"a": 1}), ("message", "m1", {"a": 2})]
        )
        monkeypatch.setattr(pg_store, "psycopg", fake_driver([FakeConn(cursor)]))
        result = store.update_item(
            "vimal",
            {"app": "message", "id": "m1"},
            "SET a = :a",
            {":a": 2},
            return_values="NONE",
        )
        assert result is None

    def test_update_item_requires_key_and_expression(self, store):
        with pytest.raises(ValueError, match="app.*id"):
            store.update_item("vimal", {"app": "m"}, "SET a = :a", {":a": 1})
        with pytest.raises(PgStoreError):
            store.update_item(
                "vimal",
                {"app": "m", "id": "1"},
                "",
                {},
            )

    def test_query_and_scan(self, monkeypatch, store):
        rows = [("user", "u1", {"name": "A"}), ("user", "u2", {"name": "B"})]
        cursor = FakeCursor(all_rows=rows)
        monkeypatch.setattr(pg_store, "psycopg", fake_driver([FakeConn(cursor)]))
        items = store.query(
            "vimal",
            key_condition_expression="app = :app",
            expression_attr_values={":app": "user"},
            limit=2,
        )
        assert [i["id"] for i in items] == ["u1", "u2"]
        sql, params = cursor.calls[0]
        assert "WHERE (app = %s::text)" in sql
        assert "ORDER BY id ASC LIMIT %s" in sql
        assert params == ["user", 2]

        cursor2 = FakeCursor(all_rows=rows)
        monkeypatch.setattr(pg_store, "psycopg", fake_driver([FakeConn(cursor2)]))
        items = store.scan(
            "vimal",
            filter_expression="attribute_exists(name)",
            expression_attr_values={},
        )
        assert len(items) == 2
        assert "data ? %s" in cursor2.calls[0][0]

    def test_query_with_filter_and_scan_filter(self, monkeypatch, store):
        cursor = FakeCursor(all_rows=[])
        monkeypatch.setattr(pg_store, "psycopg", fake_driver([FakeConn(cursor)]))
        store.query(
            "vimal",
            key_condition_expression="app = :app AND begins_with(id, :prefix)",
            expression_attr_values={":app": "user", ":prefix": "u", ":s": "Done"},
            filter_expression="#s = :s",
            expression_attr_names={"#s": "state"},
        )
        sql, params = cursor.calls[0]
        assert "begins_with" not in sql
        assert "left(id, %s) = %s" in sql
        assert params == ["user", 1, "u", "Done"]
        assert "data->>'state'" in sql

        cursor2 = FakeCursor(all_rows=[])
        monkeypatch.setattr(pg_store, "psycopg", fake_driver([FakeConn(cursor2)]))
        store.scan("vimal", filter_expression="contains(name, :needle)", expression_attr_values={":needle": "A"})
        assert "strpos" in cursor2.calls[0][0]


class TestExpressionCompiler:
    def test_compile_basic_comparison(self):
        sql, params = compile_condition_sql("app = :app", {":app": "story"})
        assert sql == "(app = %s::text)"
        assert params == ["story"]

    def test_compile_aliases_and_json_field(self):
        sql, params = compile_condition_sql(
            "#s = :state",
            {":state": "Done"},
            {"#s": "state"},
        )
        assert sql == "(data->>'state' = %s::text)"
        assert params == ["Done"]

    def test_compile_begins_with_and_and(self):
        sql, params = compile_condition_sql(
            "app = :app AND begins_with(#id, :prefix)",
            {":app": "user", ":prefix": "ab"},
            {"#id": "id"},
        )
        assert "(app = %s::text) AND (left(id, %s) = %s)" in sql
        assert params == ["user", 2, "ab"]

    def test_compile_contains(self):
        sql, params = compile_condition_sql("contains(body, :needle)", {":needle": "x"})
        assert "strpos(COALESCE(data->>'body', ''), %s) > 0" in sql
        assert params == ["x"]

    def test_compile_attribute_exists(self):
        sql, params = compile_condition_sql("attribute_exists(state)", {})
        assert sql == "(data ? %s)"
        assert params == ["state"]
        sql2, params2 = compile_condition_sql("attribute_not_exists(state)", {})
        assert sql2 == "NOT (data ? %s)"
        assert params2 == ["state"]

    def test_compile_between_in_or_not(self):
        sql, params = compile_condition_sql(
            "priority BETWEEN :low AND :high", {":low": 1, ":high": 2}
        )
        assert "BETWEEN %s::text AND %s::text" in sql
        assert params == ["1", "2"]
        sql2, params2 = compile_condition_sql(
            "state IN (:a, :b)", {":a": "Done", ":b": "Canceled"}
        )
        assert "IN (%s::text, %s::text)" in sql2
        assert params2 == ["Done", "Canceled"]
        sql3, params3 = compile_condition_sql("NOT (state = :a)", {":a": "Done"})
        assert sql3.startswith("NOT (") and params3 == ["Done"]
        sql4, _ = compile_condition_sql("state = :a OR state = :b", {":a": "a", ":b": "b"})
        assert " OR " in sql4

    def test_compile_errors(self):
        with pytest.raises(PgStoreError):
            compile_condition_sql("", {})
        with pytest.raises(PgStoreError):
            compile_condition_sql("app = :missing", {})
        with pytest.raises(PgStoreError):
            compile_condition_sql("!bad!", {})
        with pytest.raises(PgStoreError):
            compile_condition_sql("unknown_fn(app)", {})
        with pytest.raises(PgStoreError):
            compile_condition_sql("attribute_exists()", {})
        with pytest.raises(PgStoreError):
            compile_condition_sql("begins_with(app)", {})
        with pytest.raises(PgStoreError):
            compile_condition_sql("contains(app, app)", {})
        with pytest.raises(PgStoreError):
            compile_condition_sql("app =", {})
        with pytest.raises(PgStoreError):
            compile_condition_sql("(app = :a", {":a": "x"})

    def test_nested_field_sql(self):
        sql, params = compile_condition_sql("meta.owner = :owner", {":owner": "alice"})
        assert "data #>> '{meta,owner}' = %s::text" in sql
        assert params == ["alice"]


class TestConditionEvaluation:
    def test_empty_condition_true(self):
        assert evaluate_condition(None, {"state": "Done"}, {}) is True
        assert evaluate_condition("  ", None, {}) is True

    def test_attribute_exists(self):
        assert evaluate_condition("attribute_exists(state)", {"state": "Done"}, {}) is True
        assert evaluate_condition("attribute_exists(state)", {}, {}) is False
        assert evaluate_condition("attribute_exists(state)", None, {}) is False
        assert evaluate_condition("attribute_not_exists(state)", {}, {}) is True
        assert evaluate_condition("attribute_not_exists(state)", {"state": "Done"}, {}) is False

    def test_comparisons_and_boolean_logic(self):
        item = {"state": "Backlog", "priority": 2, "app": "story", "id": "COM-1"}
        assert evaluate_condition("state = :s", item, {":s": "Backlog"}) is True
        assert evaluate_condition("state <> :s", item, {":s": "Done"}) is True
        assert evaluate_condition("priority > :p", item, {":p": 1}) is True
        assert evaluate_condition("priority >= :p", item, {":p": 2}) is True
        assert evaluate_condition("priority < :p", item, {":p": 1}) is False
        assert evaluate_condition("priority <= :p", item, {":p": 2}) is True
        assert evaluate_condition("state = :a AND priority = :p", item, {":a": "Backlog", ":p": 2}) is True
        assert evaluate_condition("state = :a OR priority = :p", item, {":a": "Done", ":p": 2}) is True
        assert evaluate_condition("NOT (state = :a)", item, {":a": "Done"}) is True
        assert evaluate_condition("priority <> :p", {"priority": None}, {":p": 1}) is True

    def test_functions_and_aliases(self):
        item = {"id": "COM-12", "body": "hello world", "state": "Done"}
        assert evaluate_condition("begins_with(id, :p)", item, {":p": "COM-1"}) is True
        assert evaluate_condition("begins_with(id, :p)", item, {":p": "X"}) is False
        assert evaluate_condition("contains(body, :n)", item, {":n": "world"}) is True
        assert evaluate_condition("contains(body, :n)", item, {":n": "nope"}) is False
        assert evaluate_condition("#s = :s", item, {":s": "Done"}, {"#s": "state"}) is True
        assert evaluate_condition("attribute_exists(#s)", item, {}, {"#s": "state"}) is True

    def test_between_in_and_type_errors(self):
        item = {"priority": 2, "state": "Done"}
        assert evaluate_condition("priority BETWEEN :a AND :b", item, {":a": 1, ":b": 3}) is True
        assert evaluate_condition("priority BETWEEN :a AND :b", item, {":a": 3, ":b": 4}) is False
        assert evaluate_condition("state IN (:a, :b)", item, {":a": "Done", ":b": "X"}) is True
        assert evaluate_condition("state IN (:a, :b)", item, {":a": "A", ":b": "X"}) is False
        assert evaluate_condition("priority < :s", item, {":s": "not-a-number"}) is False
        assert evaluate_condition("priority BETWEEN :s AND :t", item, {":s": "a", ":t": "z"}) is False
        assert evaluate_condition("meta.v = :v", {"meta": {"v": "x"}}, {":v": "x"}) is True
        assert evaluate_condition("meta.v = :v", {}, {":v": "x"}) is False


class TestUpdateExpressionParser:
    def test_set_assignments(self):
        sets, removes, adds = parse_update_expression(
            "SET a = :a, #b = :b",
            {":a": 1, ":b": "x"},
            {"#b": "b"},
        )
        assert sets == {"a": 1, "b": "x"}
        assert removes == set()
        assert adds == {}

    def test_remove_and_add(self):
        sets, removes, adds = parse_update_expression(
            "REMOVE old, #tmp ADD #count :inc",
            {":inc": 1},
            {"#tmp": "tmp", "#count": "count"},
        )
        assert sets == {}
        assert removes == {"old", "tmp"}
        assert adds == {"count": 1}

    def test_invalid_expressions(self):
        with pytest.raises(PgStoreError):
            parse_update_expression("", {})
        with pytest.raises(PgStoreError):
            parse_update_expression("a = :a", {":a": 1})
        with pytest.raises(PgStoreError):
            parse_update_expression("SET a", {})
        with pytest.raises(PgStoreError):
            parse_update_expression("SET #x = :a", {":a": 1}, {})
        with pytest.raises(PgStoreError):
            parse_update_expression("ADD x :a", {})
        with pytest.raises(PgStoreError):
            parse_update_expression("DELETE x :a", {":a": 1})


class TestRowHelpers:
    def test_row_values_variants(self):
        assert pg_store._row_values(("a", "b", {"x": 1})) == ("a", "b", {"x": 1})
        assert pg_store._row_values({"app": "a", "id": "b", "data": {"x": 1}}) == (
            "a",
            "b",
            {"x": 1},
        )
        mapping = {"app": "a", "id": "b", "data": {"x": 1}}
        assert pg_store._row_values(mapping) == ("a", "b", {"x": 1})

    def test_parse_data_variants(self):
        assert pg_store._parse_data(None) == {}
        assert pg_store._parse_data('{"a": 1}') == {"a": 1}
        assert pg_store._parse_data(b'{"a": 1}') == {"a": 1}
        assert pg_store._parse_data("not-json") == {}
        assert pg_store._parse_data("[1,2]") == {}

    def test_row_to_item(self):
        assert pg_store._row_to_item(("app", "id", {"k": "v"})) == {
            "k": "v",
            "app": "app",
            "id": "id",
        }

    def test_parse_expression_errors(self):
        with pytest.raises(PgStoreError):
            parse_expression("")
        with pytest.raises(PgStoreError):
            parse_expression("state =")
        with pytest.raises(PgStoreError):
            parse_expression("state = :a trailing")
        with pytest.raises(PgStoreError):
            parse_expression("IN (:a)")


class TestMainBackendSelection:
    def test_build_store_dynamo_default(self, monkeypatch):
        import main

        monkeypatch.setattr(main.settings, "store_backend", "dynamo")
        with patch.object(main, "DynamoClient") as mock_dynamo:
            mock_dynamo.return_value = object()
            assert main.build_store() is mock_dynamo.return_value

    def test_build_store_postgres(self, monkeypatch):
        import main

        monkeypatch.setattr(main.settings, "store_backend", "postgres")
        with patch.object(main, "PgStore") as mock_pg:
            mock_pg.return_value = object()
            assert main.build_store() is mock_pg.return_value
        monkeypatch.setattr(main.settings, "store_backend", "pg")
        assert main._use_postgres_backend() is True
        monkeypatch.setattr(main.settings, "store_backend", "dynamo")
        assert main._use_postgres_backend() is False


class TestPgStoreRoutingWithFakeStore:
    def test_routes_use_injected_store(self, monkeypatch):
        import main
        from fastapi.testclient import TestClient

        fake = SimpleNamespace(
            get_item=lambda table, key: {"app": key["app"], "id": key.get("id"), "x": 1},
            put_item=lambda table, item: item,
            update_item=lambda *args, **kwargs: {"app": "a", "id": "1"},
            delete_item=lambda *args, **kwargs: True,
            query=lambda *args, **kwargs: [{"app": "a", "id": "1"}],
            scan=lambda *args, **kwargs: [{"app": "a", "id": "1"}],
        )
        monkeypatch.setattr(main, "dynamo", fake)
        with TestClient(main.app) as client:
            resp = client.get("/vimal/item/a?id=1")
            assert resp.status_code == 200
            assert resp.json()["item"]["x"] == 1
            resp = client.put(
                "/vimal/item",
                json={
                    "key": {"app": "a", "id": "1"},
                    "update_expression": "SET x = :x",
                    "expression_attr_values": {":x": 1},
                },
            )
            assert resp.status_code == 200
            resp = client.post(
                "/vimal/query",
                json={
                    "key_condition_expression": "app = :a",
                    "expression_attr_values": {":a": "a"},
                },
            )
            assert resp.status_code == 200
            assert resp.json()["count"] == 1
            resp = client.post("/vimal/scan", json={})
            assert resp.status_code == 200
            resp = client.delete("/vimal/item/a?id=1")
            assert resp.status_code == 200
