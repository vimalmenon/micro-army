"""Tests for COM-44 Clio -> Postgres agent migration script."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT_PATH = (
    Path(__file__).resolve().parents[1]
    / "scripts"
    / "migrate_agents_clio_to_postgres.py"
)


@pytest.fixture(scope="module")
def migrate() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "migrate_agents_clio_to_postgres", SCRIPT_PATH
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class FakeCursor:
    def __init__(self, rows=None):
        self._rows = list(rows or [])

    def fetchall(self):
        return list(self._rows)


class FakeConn:
    def __init__(self, rows=None):
        self.rows = list(rows or [])
        self.calls = []
        self.committed = False
        self.rolled_back = False

    def execute(self, sql, params=None):
        normalized = " ".join(sql.split())
        self.calls.append((normalized, params))
        if normalized.startswith("SELECT id, agent_id"):
            return FakeCursor(self.rows)
        return FakeCursor()

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True


def patch_conn(monkeypatch, *conns):
    queue = list(conns)

    @contextmanager
    def fake_get_connection():
        yield queue.pop(0) if queue else FakeConn()

    import pg_store

    monkeypatch.setattr(pg_store, "get_connection", fake_get_connection)


def pg_row(
    agent_id="oracle",
    *,
    row_id="uuid-oracle",
    parent_id=None,
    profile_enabled=True,
    deleted=False,
):
    return (
        row_id,
        agent_id,
        "Oracle",
        "Root",
        ["Make decisions"],
        parent_id,
        profile_enabled,
        [{"text": "Make decisions"}],
        True,
        True,
        deleted,
        "2026-12-29T00:00:00+00:00",
        "2026-12-29T00:00:00+00:00",
    )


def clio_doc(agent_id="oracle", **overrides):
    doc = {
        "app": "agents",
        "id": agent_id,
        "agent_id": agent_id,
        "name": "Oracle" if agent_id == "oracle" else "Code Analyst",
        "role": "Guideline-grounded business decision-maker"
        if agent_id == "oracle"
        else "Code analysis",
    }
    doc.update(overrides)
    return doc


class TestNormalizationAndValidation:
    def test_normalizes_dedupes_and_skips_tombstones(self, migrate):
        items = [
            clio_doc("oracle"),
            clio_doc("oracle", role="Updated role"),
            {"agent_id": "old-agent", "deleted": True},
            {"id": "po", "name": "Product Owner", "role": "Backlog ownership"},
            {"id": "product-owner", "name": "Product Owner", "role": "Backlog ownership"},
        ]
        records, stats = migrate._normalize_clio_items(items)

        assert [r.agent_id for r in records] == ["oracle", "product-owner"]
        assert stats["source_count"] == 5
        assert stats["duplicates_resolved"] == 2
        assert stats["tombstones_skipped"] == 1
        assert stats["validated"] == 2

    def test_malformed_item_raises_validation_error(self, migrate):
        with pytest.raises(migrate.AgentValidationError, match="malformed"):
            migrate._normalize_clio_items([{"agent_id": "broken"}])

    def test_unknown_parent_fails_validation(self, migrate):
        items = [
            clio_doc(
                "custom-agent",
                name="Custom Agent",
                role="Helper",
                parent_id="ghost",
            )
        ]
        with pytest.raises(migrate.AgentValidationError, match="unknown parent"):
            migrate._normalize_clio_items(items)

    def test_cycle_fails_validation(self, migrate):
        items = [
            clio_doc("a", name="A", role="Helper", parent_id="b"),
            clio_doc("b", name="B", role="Helper", parent_id="a"),
        ]
        with pytest.raises(migrate.AgentValidationError, match="cycle"):
            migrate._normalize_clio_items(items)


class TestDryRun:
    def test_dry_run_reports_plan_without_writes(self, migrate, monkeypatch, tmp_path):
        conn = FakeConn(rows=[pg_row("oracle")])
        patch_conn(monkeypatch, conn)
        backup = tmp_path / "backup.json"
        items = [
            clio_doc("oracle"),
            clio_doc("seo", name="SEO Agent", role="SEO"),
            clio_doc("product-owner", name="Product Owner", role="Backlog ownership"),
        ]

        result = asyncio.run(
            migrate.migrate_agents(items=items, apply=False, backup_path=backup)
        )

        assert result["mode"] == "dry-run"
        assert result["written"] == 0
        assert result["would_update"] == ["oracle"]
        assert result["would_create"] == ["product-owner", "seo"]
        assert result["would_migrate"] == ["oracle", "product-owner", "seo"]
        assert result["agents"] == [
            {"agent_id": "oracle", "action": "update", "parent_id": None},
            {"agent_id": "product-owner", "action": "create", "parent_id": "oracle"},
            {"agent_id": "seo", "action": "create", "parent_id": "product-owner"},
        ]
        assert not backup.exists()
        assert len(conn.calls) == 1
        assert conn.calls[0][0].startswith("SELECT id, agent_id")

    def test_dry_run_alias_and_db_unavailable_still_reports(self, migrate, monkeypatch):
        def fail_connection():
            raise RuntimeError("Database URL is not configured")

        import pg_store

        monkeypatch.setattr(pg_store, "get_connection", fail_connection)
        result = asyncio.run(
            migrate.migrate_agents(
                items=[clio_doc("oracle")], dry_run=True, backup_path="unused.json"
            )
        )
        assert result["would_create"] == ["oracle"]
        assert "warning" in result


class TestApply:
    def test_apply_upserts_parent_first_and_writes_backup(
        self, migrate, monkeypatch, tmp_path
    ):
        conn = FakeConn(rows=[pg_row("oracle")])
        patch_conn(monkeypatch, conn)
        backup = tmp_path / "backup.json"
        items = [
            clio_doc(
                "code-analyst",
                name="Code Analyst",
                role="Code analysis",
                parent_id="oracle",
            ),
            clio_doc("oracle"),
        ]

        result = asyncio.run(
            migrate.migrate_agents(items=items, apply=True, backup_path=backup)
        )

        assert result["mode"] == "apply"
        assert result["created"] == ["code-analyst"]
        assert result["updated"] == ["oracle"]
        assert result["written"] == 2
        assert result["duplicates_resolved"] == 0
        assert backup.exists()
        saved = json.loads(backup.read_text())
        assert saved["format"] == migrate.BACKUP_FORMAT
        assert saved["count"] == 1
        assert saved["rows"][0]["agent_id"] == "oracle"

        sql_calls = [call for call in conn.calls if "INSERT INTO agents" in call[0]]
        assert len(sql_calls) == 2
        # Parent oracle upserted before child code-analyst.
        assert sql_calls[0][1][0] == "oracle"
        assert sql_calls[1][1][0] == "code-analyst"
        assert sql_calls[1][1][4] == "oracle"
        assert "ON CONFLICT (agent_id) DO UPDATE" in sql_calls[0][0]
        assert any("CREATE TABLE IF NOT EXISTS agents" in call[0] for call in conn.calls)

    def test_apply_updates_existing_without_creating_duplicate(
        self, migrate, monkeypatch, tmp_path
    ):
        conn = FakeConn(rows=[pg_row("oracle")])
        patch_conn(monkeypatch, conn)
        result = asyncio.run(
            migrate.migrate_agents(
                items=[clio_doc("oracle", role="New role")],
                apply=True,
                backup_path=tmp_path / "b.json",
            )
        )
        assert result["updated"] == ["oracle"]
        assert result["created"] == []
        upserts = [c for c in conn.calls if "INSERT INTO agents" in c[0]]
        assert len(upserts) == 1
        assert upserts[0][1][0] == "oracle"

    def test_apply_skip_existing(self, migrate, monkeypatch, tmp_path):
        conn = FakeConn(rows=[pg_row("oracle")])
        patch_conn(monkeypatch, conn)
        result = asyncio.run(
            migrate.migrate_agents(
                items=[clio_doc("oracle")],
                apply=True,
                skip_existing=True,
                backup_path=tmp_path / "b.json",
            )
        )
        assert result["skipped"] == ["oracle"]
        assert result["written"] == 0
        assert not any("INSERT INTO agents" in c[0] for c in conn.calls)

    def test_apply_validation_failure_aborts_before_any_db_call(
        self, migrate, monkeypatch, tmp_path
    ):
        called = []

        def fail_connection():
            called.append(True)
            raise AssertionError("DB should not be touched on validation failure")

        import pg_store

        monkeypatch.setattr(pg_store, "get_connection", fail_connection)
        backup = tmp_path / "b.json"
        with pytest.raises(migrate.AgentValidationError):
            asyncio.run(
                migrate.migrate_agents(
                    items=[
                        clio_doc("x", name="X", role="Helper", parent_id="ghost")
                    ],
                    apply=True,
                    backup_path=backup,
                )
            )
        assert called == []
        assert not backup.exists()


class TestClioFetch:
    def test_query_error_wrapped_as_migration_error(self, migrate):
        async def fail_query(*args, **kwargs):
            raise RuntimeError("clio down")

        with pytest.raises(migrate.AgentMigrationError, match="failed to read agents"):
            asyncio.run(
                migrate.migrate_agents(items=None, query_fn=fail_query, dry_run=True)
            )

    def test_sync_query_fn_supported(self, migrate):
        result = asyncio.run(
            migrate.migrate_agents(
                items=None,
                query_fn=lambda app, strict=True: [clio_doc("oracle")],
                dry_run=True,
            )
        )
        assert result["validated"] == 1


class TestRollback:
    def _write_backup(self, migrate, path, rows):
        path.write_text(
            json.dumps(
                {
                    "format": migrate.BACKUP_FORMAT,
                    "created_at": "2026-12-29T00:00:00+00:00",
                    "count": len(rows),
                    "rows": rows,
                }
            )
        )

    def test_rollback_removes_migrated_and_restores_backup_rows(
        self, migrate, monkeypatch, tmp_path
    ):
        backup = tmp_path / "backup.json"
        self._write_backup(
            migrate,
            backup,
            [
                {
                    "id": "uuid-oracle",
                    "agent_id": "oracle",
                    "name": "Oracle Original",
                    "role": "Root",
                    "responsibilities": ["Make decisions"],
                    "parent_id": None,
                    "profile_enabled": True,
                    "objectives": [{"text": "Make decisions"}],
                    "lessons_enabled": True,
                    "inherits_objectives": True,
                    "deleted": False,
                    "created_at": "2026-12-28T00:00:00+00:00",
                    "updated_at": "2026-12-28T00:00:00+00:00",
                }
            ],
        )
        conn = FakeConn(rows=[pg_row("oracle"), pg_row("code-analyst", row_id="uuid-ca", parent_id="uuid-oracle")])
        patch_conn(monkeypatch, conn)

        result = migrate.rollback_migration(backup)

        assert result["mode"] == "rollback"
        assert result["removed"] == ["code-analyst"]
        assert result["restored"] == 1
        assert any(
            call[0] == "DELETE FROM agents WHERE agent_id = %s"
            and call[1] == ("code-analyst",)
            for call in conn.calls
        )
        restore_calls = [c for c in conn.calls if "INSERT INTO agents" in c[0]]
        assert len(restore_calls) == 1
        assert restore_calls[0][1][1] == "oracle"
        assert restore_calls[0][1][2] == "Oracle Original"

    def test_rollback_orders_parents_before_children(self, migrate, monkeypatch, tmp_path):
        backup = tmp_path / "backup.json"
        self._write_backup(
            migrate,
            backup,
            [
                {
                    "id": "uuid-child",
                    "agent_id": "code-analyst",
                    "name": "Code Analyst",
                    "role": "Code analysis",
                    "responsibilities": [],
                    "parent_id": "uuid-oracle",
                    "profile_enabled": True,
                    "objectives": [],
                    "lessons_enabled": True,
                    "inherits_objectives": True,
                    "deleted": False,
                    "created_at": "2026-12-28T00:00:00+00:00",
                    "updated_at": "2026-12-28T00:00:00+00:00",
                },
                {
                    "id": "uuid-oracle",
                    "agent_id": "oracle",
                    "name": "Oracle",
                    "role": "Root",
                    "responsibilities": [],
                    "parent_id": None,
                    "profile_enabled": True,
                    "objectives": [],
                    "lessons_enabled": True,
                    "inherits_objectives": True,
                    "deleted": False,
                    "created_at": "2026-12-28T00:00:00+00:00",
                    "updated_at": "2026-12-28T00:00:00+00:00",
                },
            ],
        )
        conn = FakeConn(rows=[])
        patch_conn(monkeypatch, conn)

        migrate.rollback_migration(backup)

        restores = [c for c in conn.calls if "INSERT INTO agents" in c[0]]
        assert [c[1][1] for c in restores] == ["oracle", "code-analyst"]

    def test_invalid_backup_raises(self, migrate, tmp_path):
        bad = tmp_path / "bad.json"
        bad.write_text(json.dumps({"format": "wrong", "rows": []}))
        with pytest.raises(migrate.AgentMigrationError, match="invalid agent backup"):
            migrate.rollback_migration(bad)

        with pytest.raises(migrate.AgentMigrationError, match="could not read backup"):
            migrate.rollback_migration(tmp_path / "missing.json")


class TestCLI:
    def test_parser_defaults_to_dry_run(self, migrate):
        args = migrate.build_parser().parse_args([])
        assert args.apply is False
        assert args.rollback is False
        assert args.dry_run is False

    def test_main_dry_run_prints_json(self, migrate, monkeypatch, capsys):
        async def fake_migrate(**kwargs):
            assert kwargs["apply"] is False
            return {"mode": "dry-run", "would_migrate": ["oracle"]}

        monkeypatch.setattr(migrate, "migrate_agents", fake_migrate)
        assert migrate.main(["--dry-run"]) == 0
        out = json.loads(capsys.readouterr().out)
        assert out["would_migrate"] == ["oracle"]

    def test_main_apply_error_returns_nonzero(self, migrate, monkeypatch, capsys):
        async def fail_migrate(**kwargs):
            raise migrate.AgentValidationError("bad data")

        monkeypatch.setattr(migrate, "migrate_agents", fail_migrate)
        assert migrate.main(["--apply"]) == 1
        captured = capsys.readouterr()
        assert "bad data" in captured.err

    def test_main_rollback(self, migrate, monkeypatch, capsys):
        monkeypatch.setattr(
            migrate,
            "rollback_migration",
            lambda path: {"mode": "rollback", "backup_file": str(path)},
        )
        assert migrate.main(["--rollback", "--backup-file", "backup.json"]) == 0
        out = json.loads(capsys.readouterr().out)
        assert out["backup_file"] == "backup.json"
