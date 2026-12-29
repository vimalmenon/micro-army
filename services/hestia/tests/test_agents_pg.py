"""Tests for Postgres agent registry schema (COM-42).

Covers the migration DDL (required columns, indexes, FK), reversible down
migration, CRUD helpers, profile_enabled boolean conversion and seeding.
"""

from __future__ import annotations

import asyncio
import json
from contextlib import contextmanager
import pytest

import agents_pg
from agent_registry import AgentRegistryRecord


class FakeCursor:
    def __init__(self, one=None, all_rows=None):
        self._one = one
        self._all = list(all_rows or [])

    def fetchone(self):
        return self._one

    def fetchall(self):
        return list(self._all)


class FakeConn:
    def __init__(self, one=None, all_rows=None):
        self.calls = []
        self._cursor = FakeCursor(one=one, all_rows=all_rows)

    def execute(self, sql, params=None):
        self.calls.append((" ".join(sql.split()), params))
        return self._cursor


def patch_conn(monkeypatch, *conns):
    """Patch agents_pg.get_connection with a contextmanager yielding conns."""
    queue = list(conns)

    @contextmanager
    def fake_get_connection():
        yield queue.pop(0) if queue else FakeConn()

    monkeypatch.setattr(agents_pg, "get_connection", fake_get_connection)


def make_record(**overrides):
    data = {
        "agent_id": "code-analyst",
        "name": "Code Analyst",
        "role": "Code analysis",
        "responsibilities": ["Review code"],
        "parent_id": "oracle",
        "profile_enabled": ["completeautomate", "vimalmenon"],
        "objectives": [{"text": "Review code", "metric": None}],
        "lessons_enabled": True,
        "inherits_objectives": True,
    }
    data.update(overrides)
    return AgentRegistryRecord(**data)


class TestSchema:
    def test_init_schema_runs_schema_ddl(self, monkeypatch):
        conn = FakeConn()
        patch_conn(monkeypatch, conn)

        agents_pg.init_schema()

        assert len(conn.calls) == 1
        sql = conn.calls[0][0]
        assert "CREATE TABLE IF NOT EXISTS agents" in sql
        assert "id UUID PRIMARY KEY" in sql
        assert "agent_id TEXT NOT NULL UNIQUE" in sql
        assert "name TEXT NOT NULL" in sql
        assert "role TEXT" in sql
        assert "responsibilities JSONB NOT NULL DEFAULT '[]'::jsonb" in sql
        assert "parent_id UUID REFERENCES agents(id) ON DELETE SET NULL" in sql
        assert "profile_enabled BOOLEAN NOT NULL DEFAULT TRUE" in sql
        assert "objectives JSONB NOT NULL DEFAULT '[]'::jsonb" in sql
        assert "lessons_enabled BOOLEAN NOT NULL DEFAULT TRUE" in sql
        assert "created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()" in sql
        assert "updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()" in sql

    def test_init_schema_creates_agent_id_and_parent_id_indexes(self, monkeypatch):
        conn = FakeConn()
        patch_conn(monkeypatch, conn)

        agents_pg.init_schema()

        sql = conn.calls[0][0]
        assert "CREATE INDEX IF NOT EXISTS idx_agents_agent_id ON agents(agent_id)" in sql
        assert "CREATE INDEX IF NOT EXISTS idx_agents_parent_id ON agents(parent_id)" in sql

    def test_init_schema_enforces_foreign_key(self, monkeypatch):
        conn = FakeConn()
        patch_conn(monkeypatch, conn)

        agents_pg.init_schema()

        sql = conn.calls[0][0]
        assert "REFERENCES agents(id)" in sql
        assert "ON DELETE SET NULL" in sql

    def test_down_migration_drops_table(self, monkeypatch):
        conn = FakeConn()
        patch_conn(monkeypatch, conn)

        agents_pg.down_migration()

        assert len(conn.calls) == 1
        assert conn.calls[0][0] == "DROP TABLE IF EXISTS agents CASCADE"

    def test_migration_is_reversible(self, monkeypatch):
        drop_conn = FakeConn()
        init_conn = FakeConn()
        patch_conn(monkeypatch, drop_conn, init_conn)

        agents_pg.down_migration()
        agents_pg.init_schema()

        assert "DROP TABLE" in drop_conn.calls[0][0]
        assert "CREATE TABLE IF NOT EXISTS agents" in init_conn.calls[0][0]


class TestCRUD:
    def test_create_agent_inserts_record(self, monkeypatch):
        conn = FakeConn()
        patch_conn(monkeypatch, conn)
        record = make_record()

        result = asyncio.run(agents_pg.create_agent(record))

        assert result is record
        sql, params = conn.calls[0]
        assert "INSERT INTO agents" in sql
        assert "(SELECT id FROM agents WHERE agent_id = %s)" in sql
        assert params[0] == "code-analyst"
        assert json.loads(params[3]) == ["Review code"]
        assert params[4] == "oracle"
        assert params[5] is True  # profile_enabled boolean
        assert params[6] == json.dumps(record.objectives)

    def test_get_agent_returns_record_with_aliases_and_profile(self, monkeypatch):
        row = (
            "product-owner",
            "Product Owner",
            "Backlog ownership",
            ["Prioritize stories"],
            "oracle",
            True,
            [{"text": "Prioritize stories"}],
            True,
            True,
        )
        conn = FakeConn(one=row)
        patch_conn(monkeypatch, conn)

        result = asyncio.run(agents_pg.get_agent("po"))

        assert result is not None
        assert result.agent_id == "product-owner"
        assert result.parent_id == "oracle"
        assert result.profile_enabled == list(agents_pg.STORY_PROFILES)
        sql, params = conn.calls[0]
        assert "LEFT JOIN agents p ON p.id = a.parent_id" in sql
        assert params == ("product-owner",)

    def test_get_agent_not_found(self, monkeypatch):
        conn = FakeConn(one=None)
        patch_conn(monkeypatch, conn)

        assert asyncio.run(agents_pg.get_agent("missing")) is None

    def test_get_agent_parses_profile_list_from_json_row(self, monkeypatch):
        row = (
            "oracle",
            "Oracle",
            "Root",
            "[]",
            None,
            '["vimalmenon"]',
            "[]",
            True,
            True,
        )
        conn = FakeConn(one=row)
        patch_conn(monkeypatch, conn)

        result = asyncio.run(agents_pg.get_agent("oracle"))

        assert result is not None
        assert result.profile_enabled == ["vimalmenon"]

    def test_list_agents_active_and_profile_filter(self, monkeypatch):
        rows = [
            ("oracle", "Oracle", "Root", "[]", None, True, "[]", True, True),
            (
                "seo",
                "SEO Agent",
                "SEO",
                "[]",
                "oracle",
                '["vimalmenon"]',
                "[]",
                True,
                True,
            ),
        ]
        conn = FakeConn(all_rows=rows)
        patch_conn(monkeypatch, conn)

        result = asyncio.run(agents_pg.list_agents(profile="admin"))

        assert [r.agent_id for r in result] == ["oracle"]
        sql, _params = conn.calls[0]
        assert "WHERE a.deleted = false" in sql
        assert "ORDER BY a.agent_id" in sql

    def test_list_agents_include_deleted(self, monkeypatch):
        rows = [("oracle", "Oracle", "Root", "[]", None, True, "[]", True, True)]
        conn = FakeConn(all_rows=rows)
        patch_conn(monkeypatch, conn)

        result = asyncio.run(agents_pg.list_agents(include_deleted=True))

        assert [r.agent_id for r in result] == ["oracle"]
        sql, _params = conn.calls[0]
        assert "WHERE a.deleted = false" not in sql

    def test_list_agents_skips_malformed_rows(self, monkeypatch):
        good = ("oracle", "Oracle", "Root", "[]", None, True, "[]", True, True)
        bad = ("broken", "Broken", "Root", "not json", None, True, "[]", True, True)
        conn = FakeConn(all_rows=[good, bad])
        patch_conn(monkeypatch, conn)

        result = asyncio.run(agents_pg.list_agents())

        assert [r.agent_id for r in result] == ["oracle"]

    def test_update_agent_updates_fields(self, monkeypatch):
        conn = FakeConn()
        patch_conn(monkeypatch, conn)
        record = make_record(name="Code Analyst Updated", profile_enabled=True)

        result = asyncio.run(agents_pg.update_agent(record))

        assert result is record
        sql, params = conn.calls[0]
        assert "UPDATE agents" in sql
        assert "parent_id = (SELECT id FROM agents WHERE agent_id = %s)" in sql
        assert params[0] == "Code Analyst Updated"
        assert params[3] == "oracle"
        assert params[4] is True
        assert params[-1] == "code-analyst"

    def test_delete_agent_reparents_children_and_soft_deletes(self, monkeypatch):
        conn = FakeConn(one=("uuid-oracle", "uuid-root"))
        patch_conn(monkeypatch, conn)

        result = asyncio.run(agents_pg.delete_agent("oracle"))

        assert result is True
        assert len(conn.calls) == 3
        assert conn.calls[0][0] == "SELECT id, parent_id FROM agents WHERE agent_id = %s"
        assert conn.calls[1][1] == ("uuid-root", "uuid-oracle")
        assert "SET deleted = true" in conn.calls[2][0]

    def test_delete_agent_not_found(self, monkeypatch):
        conn = FakeConn(one=None)
        patch_conn(monkeypatch, conn)

        assert asyncio.run(agents_pg.delete_agent("missing")) is False


class TestDefaultsAndSeeding:
    def test_default_record_and_registry(self):
        record = agents_pg.default_record("po")

        assert record is not None
        assert record.agent_id == "product-owner"
        assert record.parent_id == "oracle"
        assert record.profile_enabled
        assert agents_pg.default_record("does-not-exist") is None
        assert "oracle" in agents_pg.default_registry()

    def test_seed_default_agents_creates_and_skips(self, monkeypatch):
        calls = []

        async def fake_get(agent_id):
            return object() if agent_id == "oracle" else None

        async def fake_create(record):
            calls.append(("create", record.agent_id))
            return record

        async def fake_update(record):
            calls.append(("update", record.agent_id))
            return record

        monkeypatch.setattr(agents_pg, "get_agent", fake_get)
        monkeypatch.setattr(agents_pg, "create_agent", fake_create)
        monkeypatch.setattr(agents_pg, "update_agent", fake_update)

        result = asyncio.run(agents_pg.seed_default_agents())

        assert result["total_defaults"] == len(agents_pg.default_registry())
        assert "oracle" in result["skipped"]
        assert "oracle" not in result["seeded"]
        assert ("create", "product-owner") in calls

    def test_seed_default_agents_handles_errors(self, monkeypatch):
        async def fake_get(agent_id):
            return None

        async def fake_create(record):
            raise RuntimeError("db down")

        monkeypatch.setattr(agents_pg, "get_agent", fake_get)
        monkeypatch.setattr(agents_pg, "create_agent", fake_create)

        result = asyncio.run(agents_pg.seed_default_agents())

        assert result["seeded"] == []
        assert set(result["skipped"]) == set(agents_pg.default_registry())


class TestProfileEnabledConversion:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            (True, True),
            (False, False),
            (["admin"], True),
            ([], False),
            (("admin",), True),
        ],
    )
    def test_to_bool(self, value, expected):
        assert agents_pg._profile_enabled_to_bool(value) is expected

    def test_from_row_variants(self):
        assert agents_pg._profile_enabled_from_row(["a"]) == ["a"]
        assert agents_pg._profile_enabled_from_row(("a", "b")) == ["a", "b"]
        assert agents_pg._profile_enabled_from_row('["a"]') == ["a"]
        assert agents_pg._profile_enabled_from_row("true") == list(
            agents_pg.STORY_PROFILES
        )
        assert agents_pg._profile_enabled_from_row("false") == []
        assert agents_pg._profile_enabled_from_row(True) == list(
            agents_pg.STORY_PROFILES
        )
        assert agents_pg._profile_enabled_from_row(False) == []


class TestSerialization:
    def test_row_to_record_malformed_returns_none(self, caplog):
        with caplog.at_level("WARNING"):
            result = agents_pg._row_to_record(("bad",) * 9)

        assert result is None
        assert "failed to convert row to record" in caplog.text

    def test_canonical_agent_id_and_helpers(self):
        assert agents_pg._strip("  oracle ") == "oracle"
        assert agents_pg._strip(None) == ""
        assert agents_pg._canonical_agent_id("PO") == "product-owner"
        assert agents_pg._now()
