"""Tests for the DB-backed profile:admin backfill script (dry-run/apply/rollback)."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "backfill_profile_admin.py"


def _load_script():
    spec = importlib.util.spec_from_file_location(
        "mnemosyne_backfill_profile_admin", SCRIPT
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


backfill = _load_script()

ROWS = [
    {"identifier": "COM-1", "label": "Backend"},
    {"identifier": "COM-1", "label": "P2"},
    {"identifier": "COM-2", "label": "profile:vimalmenon"},
    {"identifier": "COM-3", "label": None},
    {"identifier": "COM-4", "label": "profile:"},
    {"identifier": "COM-5", "label": "not-profile:x"},
]


class FakeCursor:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return list(self._rows)


class FakeConnection:
    def __init__(self, rows, fail_on_insert=False):
        self.rows = rows
        self.fail_on_insert = fail_on_insert
        self.statements = []
        self.commits = 0
        self.rollbacks = 0
        self.closed = False

    def execute(self, sql, params=()):
        self.statements.append((sql, params))
        if sql.lstrip().upper().startswith("SELECT"):
            return FakeCursor(self.rows)
        if self.fail_on_insert:
            raise RuntimeError("insert failed")
        return FakeCursor([])

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        self.closed = True

    @property
    def inserts(self):
        return [
            params
            for sql, params in self.statements
            if sql.lstrip().upper().startswith("INSERT")
        ]


def test_dry_run_reports_counts_and_writes_nothing(capsys):
    conn = FakeConnection(ROWS)
    with patch.object(backfill.db, "get_connection", return_value=conn) as connect:
        result = backfill.run_backfill(apply_writes=False)

    assert result == {"scanned": 5, "skipped": 2, "updated": 0}
    connect.assert_called_once_with()
    assert conn.inserts == []
    assert conn.commits == 0
    assert conn.rollbacks == 0
    assert conn.closed is True
    out = capsys.readouterr().out
    assert "Scanned: 5, Skipped: 2, Updated: 0" in out
    assert backfill.DRY_RUN_LINE in out


def test_apply_commits_inserts_and_prints_post_commit_counts(capsys):
    conn = FakeConnection(ROWS)
    with patch.object(backfill.db, "get_connection", return_value=conn) as connect:
        result = backfill.run_backfill(apply_writes=True)

    assert result == {"scanned": 5, "skipped": 2, "updated": 3}
    connect.assert_called_once_with()
    assert conn.inserts == [
        ("COM-1", "profile:admin"),
        ("COM-3", "profile:admin"),
        ("COM-5", "profile:admin"),
    ]
    assert conn.commits == 1
    assert conn.rollbacks == 0
    assert conn.closed is True
    out = capsys.readouterr().out
    assert "Scanned: 5, Skipped: 2, Updated: 3" in out
    assert backfill.DRY_RUN_LINE not in out


def test_apply_skips_any_issue_with_a_profile_prefixed_label(capsys):
    rows = [
        {"identifier": "COM-10", "label": "profile:admin"},
        {"identifier": "COM-11", "label": "profile:mobile"},
        {"identifier": "COM-12", "label": "profile:"},
        {"identifier": "COM-13", "label": "Backend"},
    ]
    conn = FakeConnection(rows)
    with patch.object(backfill.db, "get_connection", return_value=conn):
        result = backfill.run_backfill(apply_writes=True)

    assert result == {"scanned": 4, "skipped": 3, "updated": 1}
    assert conn.inserts == [("COM-13", "profile:admin")]
    assert all(
        params[0] not in {"COM-10", "COM-11", "COM-12"} for params in conn.inserts
    )
    assert conn.commits == 1
    assert "Scanned: 4, Skipped: 3, Updated: 1" in capsys.readouterr().out


def test_apply_rolls_back_on_exception_during_apply(capsys):
    conn = FakeConnection(ROWS, fail_on_insert=True)
    with (
        patch.object(backfill.db, "get_connection", return_value=conn) as connect,
        patch.object(backfill.logger, "error") as log_error,
    ):
        with pytest.raises(RuntimeError, match="insert failed"):
            backfill.run_backfill(apply_writes=True)

    connect.assert_called_once_with()
    assert conn.rollbacks == 1
    assert conn.commits == 0
    assert conn.closed is True
    assert conn.inserts == [("COM-1", "profile:admin")]
    assert "Updated:" not in capsys.readouterr().out
    log_error.assert_called_once()


def test_classify_issue_and_plan_handle_profile_labels():
    assert backfill.classify_issue({"labels": ["profile:admin"]}) == "skip"
    assert backfill.classify_issue({"labels": ["profile:"]}) == "skip"
    assert backfill.classify_issue({"labels": ["not-profile:admin"]}) == "update"
    assert backfill.classify_issue({"labels": []}) == "update"
    assert backfill.classify_issue({}) == "update"
    assert backfill.build_plan(backfill.scan_issues(FakeConnection(ROWS))) == {
        "scanned": 5,
        "skipped": 2,
        "updates": ["COM-1", "COM-3", "COM-5"],
    }


def test_scan_issues_supports_tuple_rows_and_skips_missing_identifiers():
    rows = [("COM-9", "Backend"), (None, "orphan"), ("COM-9", "profile:admin")]
    issues = backfill.scan_issues(FakeConnection(rows))
    assert issues == [{"identifier": "COM-9", "labels": ["Backend", "profile:admin"]}]


def test_parser_defaults_to_dry_run_and_rejects_both_flags():
    assert backfill.build_parser().parse_args([]).dry_run is True
    assert backfill.build_parser().parse_args([]).apply is False
    assert backfill.build_parser().parse_args(["--dry-run"]).dry_run is True
    applied = backfill.build_parser().parse_args(["--apply"])
    assert applied.dry_run is False
    assert applied.apply is True
    with pytest.raises(SystemExit) as exc:
        backfill.build_parser().parse_args(["--dry-run", "--apply"])
    assert exc.value.code == 2


def test_main_uses_dry_run_by_default_and_apply_flag():
    run = MagicMock(return_value={"scanned": 0, "skipped": 0, "updated": 0})
    with patch.object(backfill, "run_backfill", new=run):
        assert backfill.main([]) == 0
        assert backfill.main(["--apply"]) == 0
    assert run.call_args_list[0].kwargs == {"apply_writes": False}
    assert run.call_args_list[1].kwargs == {"apply_writes": True}
