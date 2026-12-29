"""Tests for COM-37 Clio -> Postgres improvements migration script."""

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
    / "migrate_improvements_clio_to_postgres.py"
)


@pytest.fixture(scope="module")
def migrate() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "migrate_improvements_clio_to_postgres", SCRIPT_PATH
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
        if normalized.startswith("SELECT id, title"):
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


def pg_row(improvement_id="imp-1", **overrides):
    defaults = {
        "id": improvement_id,
        "title": "Test Improvement",
        "description": "A test improvement",
        "acceptance_criteria": "Given X, When Y, Then Z",
        "priority": "high",
        "category": "testing",
        "scope": "admin",
        "evidence": "Test evidence",
        "proposer": "code-analyst",
        "status": "proposed",
        "story_id": None,
        "epic_id": None,
        "created_at": "2026-12-29T00:00:00+00:00",
        "updated_at": "2026-12-29T00:00:00+00:00",
    }
    defaults.update(overrides)
    # Import the module to get IMPROVEMENT_COLUMNS
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "migrate_improvements_clio_to_postgres", SCRIPT_PATH
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return tuple(defaults[col] for col in module.IMPROVEMENT_COLUMNS)


def clio_doc(improvement_id="imp-1", **overrides):
    doc = {
        "app": "improvements",
        "id": improvement_id,
        "title": "Test Improvement",
        "description": "A test improvement",
        "acceptance_criteria": "Given X, When Y, Then Z",
        "priority": "high",
        "category": "testing",
        "scope": "admin",
        "evidence": "Test evidence",
        "proposer": "code-analyst",
        "status": "proposed",
        "created_at": "2026-12-29T00:00:00+00:00",
        "updated_at": "2026-12-29T00:00:00+00:00",
    }
    doc.update(overrides)
    return doc


class TestNormalizationAndValidation:
    def test_normalizes_dedupes_and_skips_invalid(self, migrate):
        items = [
            clio_doc("imp-1"),
            clio_doc("imp-1", title="Updated title"),  # duplicate
            clio_doc("imp-2", title="Second improvement"),
            {"id": "imp-3"},  # missing required fields
            {"not_id": "imp-4"},  # no id field
        ]
        records, stats = migrate._normalize_clio_items(items)

        assert len(records) == 2
        assert {r.id for r in records} == {"imp-1", "imp-2"}
        assert stats["source_count"] == 5
        assert stats["duplicates_resolved"] == 1
        assert stats["invalid_skipped"] == 2
        assert stats["validated"] == 2

    def test_invalid_enum_is_skipped(self, migrate):
        items = [clio_doc("imp-1", priority="invalid")]
        records, stats = migrate._normalize_clio_items(items)
        assert len(records) == 0
        assert stats["invalid_skipped"] == 1

    def test_missing_required_field_is_skipped(self, migrate):
        items = [clio_doc("imp-1", title="")]
        records, stats = migrate._normalize_clio_items(items)
        assert len(records) == 0
        assert stats["invalid_skipped"] == 1


class TestDryRun:
    def test_dry_run_reports_plan_without_writes(self, migrate, monkeypatch, tmp_path):
        conn = FakeConn(rows=[pg_row("imp-1")])
        patch_conn(monkeypatch, conn)
        backup = tmp_path / "backup.json"
        items = [
            clio_doc("imp-1"),
            clio_doc("imp-2", title="Second improvement"),
            clio_doc("imp-3", title="Third improvement"),
        ]

        result = asyncio.run(
            migrate.migrate_improvements(items=items, apply=False, backup_path=backup)
        )

        assert result["mode"] == "dry-run"
        assert result["written"] == 0
        assert result["would_update"] == ["imp-1"]
        assert set(result["would_create"]) == {"imp-2", "imp-3"}
        assert set(result["would_migrate"]) == {"imp-1", "imp-2", "imp-3"}
        assert not backup.exists()
        assert len(conn.calls) == 1
        assert conn.calls[0][0].startswith("SELECT id, title")

    def test_dry_run_with_db_unavailable_still_reports(self, migrate, monkeypatch):
        def fail_connection():
            raise RuntimeError("Database URL is not configured")

        import pg_store

        monkeypatch.setattr(pg_store, "get_connection", fail_connection)
        result = asyncio.run(
            migrate.migrate_improvements(
                items=[clio_doc("imp-1")], dry_run=True, backup_path="unused.json"
            )
        )
        assert result["would_create"] == ["imp-1"]
        assert "warning" in result


class TestApply:
    def test_apply_upserts_and_writes_backup(self, migrate, monkeypatch, tmp_path):
        conn = FakeConn(rows=[pg_row("imp-1")])
        patch_conn(monkeypatch, conn)
        backup = tmp_path / "backup.json"
        items = [
            clio_doc("imp-1"),
            clio_doc("imp-2", title="Second improvement"),
        ]

        result = asyncio.run(
            migrate.migrate_improvements(items=items, apply=True, backup_path=backup)
        )

        assert result["mode"] == "apply"
        assert result["created"] == ["imp-2"]
        assert result["updated"] == ["imp-1"]
        assert result["written"] == 2
        assert result["duplicates_resolved"] == 0
        assert backup.exists()
        saved = json.loads(backup.read_text())
        assert saved["format"] == migrate.BACKUP_FORMAT
        assert saved["count"] == 1
        assert saved["rows"][0]["id"] == "imp-1"

        sql_calls = [call for call in conn.calls if "INSERT INTO improvements" in call[0]]
        assert len(sql_calls) == 2
        assert sql_calls[0][1][0] == "imp-1"
        assert sql_calls[1][1][0] == "imp-2"
        assert "ON CONFLICT (id) DO UPDATE" in sql_calls[0][0]
        assert any("CREATE TABLE IF NOT EXISTS improvements" in call[0] for call in conn.calls)

    def test_apply_updates_existing_without_creating_duplicate(
        self, migrate, monkeypatch, tmp_path
    ):
        conn = FakeConn(rows=[pg_row("imp-1")])
        patch_conn(monkeypatch, conn)
        result = asyncio.run(
            migrate.migrate_improvements(
                items=[clio_doc("imp-1", title="Updated title")],
                apply=True,
                backup_path=tmp_path / "backup.json",
            )
        )
        assert result["created"] == []
        assert result["updated"] == ["imp-1"]
        assert result["written"] == 1

    def test_apply_skip_existing_preserves_existing_rows(
        self, migrate, monkeypatch, tmp_path
    ):
        conn = FakeConn(rows=[pg_row("imp-1")])
        patch_conn(monkeypatch, conn)
        result = asyncio.run(
            migrate.migrate_improvements(
                items=[clio_doc("imp-1"), clio_doc("imp-2", title="New")],
                apply=True,
                skip_existing=True,
                backup_path=tmp_path / "backup.json",
            )
        )
        assert result["created"] == ["imp-2"]
        assert result["skipped"] == ["imp-1"]
        assert result["written"] == 1


class TestRollback:
    def test_rollback_removes_new_rows_and_restores_backup(
        self, migrate, monkeypatch, tmp_path
    ):
        backup = tmp_path / "backup.json"
        backup.write_text(
            json.dumps(
                {
                    "format": migrate.BACKUP_FORMAT,
                    "created_at": "2026-12-29T00:00:00+00:00",
                    "count": 1,
                    "rows": [
                        {
                            "id": "imp-1",
                            "title": "Original",
                            "description": "Original description",
                            "acceptance_criteria": "Given X, When Y, Then Z",
                            "priority": "high",
                            "category": "testing",
                            "scope": "admin",
                            "evidence": "Original evidence",
                            "proposer": "code-analyst",
                            "status": "proposed",
                            "story_id": None,
                            "epic_id": None,
                            "created_at": "2026-12-29T00:00:00+00:00",
                            "updated_at": "2026-12-29T00:00:00+00:00",
                        }
                    ],
                }
            )
        )

        conn = FakeConn(rows=[pg_row("imp-1"), pg_row("imp-2")])
        patch_conn(monkeypatch, conn)

        result = migrate.rollback_migration(backup)

        assert result["mode"] == "rollback"
        assert result["removed"] == ["imp-2"]
        assert result["restored"] == 1

        delete_calls = [call for call in conn.calls if "DELETE FROM improvements" in call[0]]
        assert len(delete_calls) == 1
        assert delete_calls[0][1][0] == "imp-2"

        restore_calls = [call for call in conn.calls if "INSERT INTO improvements" in call[0]]
        assert len(restore_calls) == 1
        assert restore_calls[0][1][0] == "imp-1"

    def test_rollback_with_invalid_backup_raises(self, migrate, tmp_path):
        backup = tmp_path / "invalid.json"
        backup.write_text('{"wrong": "format"}')
        with pytest.raises(migrate.ImprovementMigrationError, match="invalid"):
            migrate.rollback_migration(backup)


class TestCLI:
    def test_main_dry_run_returns_zero(self, migrate, monkeypatch, tmp_path, capsys):
        async def fake_migrate(**kwargs):
            return {
                "mode": "dry-run",
                "written": 0,
                "would_create": [],
            }

        monkeypatch.setattr(migrate, "migrate_improvements", fake_migrate)
        exit_code = migrate.main(["--dry-run"])
        assert exit_code == 0

    def test_main_apply_returns_zero(self, migrate, monkeypatch, tmp_path):
        async def fake_migrate(**kwargs):
            return {
                "mode": "apply",
                "written": 1,
                "created": ["imp-1"],
            }

        monkeypatch.setattr(migrate, "migrate_improvements", fake_migrate)
        exit_code = migrate.main(["--apply"])
        assert exit_code == 0

    def test_main_rollback_returns_zero(self, migrate, monkeypatch, tmp_path):
        def fake_rollback(backup_path):
            return {
                "mode": "rollback",
                "removed": [],
                "restored": 1,
            }

        monkeypatch.setattr(migrate, "rollback_migration", fake_rollback)
        exit_code = migrate.main(["--rollback"])
        assert exit_code == 0

    def test_main_error_returns_one(self, migrate, monkeypatch):
        async def fail(**kwargs):
            raise migrate.ImprovementMigrationError("test error")

        monkeypatch.setattr(migrate, "migrate_improvements", fail)
        exit_code = migrate.main(["--apply"])
        assert exit_code == 1
