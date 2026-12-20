import os
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock
from urllib.error import URLError

from pytest import MonkeyPatch

import backup
from backup import (
    build_backup_path,
    get_backup_status,
    is_backup_stale,
    latest_backup,
    off_pvc_copy,
    prune_old_backups,
    restore_to_scratch,
    run_backup,
)
from db import get_connection, init_schema

NOW = datetime(2024, 1, 21, 3, 0, tzinfo=timezone.utc)


def _seed_db(conn: sqlite3.Connection) -> None:
    init_schema(conn)
    conn.executescript(
        """
        INSERT INTO issues (id, title) VALUES ('COM-1', 'One'), ('COM-2', 'Two');
        INSERT INTO issue_comments (id, issue_id, body) VALUES ('c1', 'COM-1', 'Note');
        INSERT INTO issue_history (id, issue_id, field) VALUES ('h1', 'COM-1', 'state');
        INSERT INTO issue_labels (issue_id, label)
            VALUES ('COM-1', 'bug'), ('COM-1', 'storage');
        """
    )


def _set_mtime(path: Path, when: datetime) -> None:
    timestamp = when.timestamp()
    os.utime(path, (timestamp, timestamp))


def test_build_backup_path_naming(tmp_path: Path) -> None:
    assert build_backup_path(str(tmp_path), NOW) == str(
        tmp_path / "mnemosyne-20240121.db"
    )


def test_run_backup_writes_valid_snapshot(tmp_path: Path, sqlite_db_path: str) -> None:
    with closing(get_connection(sqlite_db_path)) as source:
        _seed_db(source)
        expected = source.execute("SELECT COUNT(*) FROM issues").fetchone()[0]
        dest = run_backup(sqlite_db_path, str(tmp_path / "backups"), 14, now=NOW)

    assert Path(dest).is_file()
    with closing(sqlite3.connect(dest)) as snapshot:
        assert snapshot.execute("SELECT COUNT(*) FROM issues").fetchone() == (expected,)


def test_run_backup_prunes_old(tmp_path: Path, sqlite_db_path: str) -> None:
    with closing(get_connection(sqlite_db_path)) as source:
        _seed_db(source)

    backup_dir = tmp_path / "backups"
    fresh = Path(run_backup(sqlite_db_path, str(backup_dir), 14, now=NOW))
    old_paths = []
    for days in (15, 17, 20):
        old_ts = NOW - timedelta(days=days)
        old = Path(build_backup_path(str(backup_dir), old_ts))
        old.touch()
        _set_mtime(old, old_ts)
        old_paths.append(old)

    assert run_backup(sqlite_db_path, str(backup_dir), 14, now=NOW) == str(fresh)
    assert all(not old.exists() for old in old_paths)
    assert fresh.is_file()


def test_prune_old_backups_empty_and_nonmatching(tmp_path: Path) -> None:
    assert prune_old_backups(str(tmp_path), 14, now=NOW) == 0

    notes = tmp_path / "notes.txt"
    notes.touch()
    _set_mtime(notes, NOW - timedelta(days=30))

    assert prune_old_backups(str(tmp_path), 14, now=NOW) == 0
    assert notes.is_file()


def test_is_backup_stale_boundary() -> None:
    assert is_backup_stale(None, now=NOW)
    assert not is_backup_stale(NOW - timedelta(hours=25), now=NOW)
    assert not is_backup_stale(NOW - timedelta(hours=26), now=NOW)
    assert is_backup_stale(NOW - timedelta(hours=27), now=NOW)
    assert not is_backup_stale(
        (NOW - timedelta(hours=26)).replace(tzinfo=None), now=NOW
    )


def test_latest_backup_picks_newest(tmp_path: Path) -> None:
    newest = tmp_path / "mnemosyne-20240120.db"
    older = tmp_path / "mnemosyne-20240121.db"
    newest.touch()
    older.touch()
    _set_mtime(newest, NOW)
    _set_mtime(older, NOW - timedelta(hours=1))

    assert latest_backup(str(tmp_path)) == (str(newest), NOW)


def test_get_backup_status_no_backups(tmp_path: Path) -> None:
    backup_dir = str(tmp_path / "missing")
    assert get_backup_status(backup_dir, now=NOW) == {
        "backup_dir": backup_dir,
        "last_backup": None,
        "last_backup_age_hours": None,
        "stale": True,
        "max_age_hours": 26,
        "backups_available": 0,
    }


def test_get_backup_status_fresh(tmp_path: Path, sqlite_db_path: str) -> None:
    with closing(get_connection(sqlite_db_path)) as source:
        _seed_db(source)

    backup_dir = str(tmp_path / "backups")
    dest = run_backup(sqlite_db_path, backup_dir, 14, now=NOW)
    _set_mtime(Path(dest), NOW - timedelta(minutes=80))

    assert get_backup_status(backup_dir, max_age_hours=2, now=NOW) == {
        "backup_dir": backup_dir,
        "last_backup": dest,
        "last_backup_age_hours": 1.33,
        "stale": False,
        "max_age_hours": 2,
        "backups_available": 1,
    }


def test_restore_to_scratch_verifies_counts(
    tmp_path: Path, sqlite_db_path: str
) -> None:
    with closing(get_connection(sqlite_db_path)) as source:
        _seed_db(source)

    dest = run_backup(sqlite_db_path, str(tmp_path / "backups"), 14, now=NOW)
    scratch_path = str(tmp_path / "restore-check" / "restored.db")

    assert restore_to_scratch(dest, scratch_path) == {
        "scratch_path": scratch_path,
        "integrity": "ok",
        "counts": {"issues": 2, "comments": 1, "history": 1, "labels": 2},
    }


def test_off_pvc_copy_disabled(tmp_path: Path, monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setattr(backup.settings, "off_pvc_enabled", False)

    assert off_pvc_copy(str(tmp_path / "missing.db")) is False


def test_off_pvc_copy_fail_soft(tmp_path: Path, monkeypatch: MonkeyPatch) -> None:
    path = tmp_path / "mnemosyne-20240121.db"
    path.write_bytes(b"snapshot")
    url = "http://127.0.0.1:1/nope"
    monkeypatch.setattr(backup.settings, "off_pvc_enabled", True)
    monkeypatch.setattr(backup.settings, "off_pvc_url", url)
    urlopen = Mock(side_effect=URLError("connection refused"))
    monkeypatch.setattr(backup.urllib.request, "urlopen", urlopen)

    assert off_pvc_copy(str(path)) is False
    urlopen.assert_called_once()
    request = urlopen.call_args.args[0]
    assert request.full_url == url
    assert request.get_method() == "POST"
    assert request.data == b"snapshot"


def test_run_backup_missing_source_raises(tmp_path: Path) -> None:
    import pytest

    with pytest.raises(FileNotFoundError):
        run_backup(str(tmp_path / "nope.db"), str(tmp_path / "backups"), 14, now=NOW)


def test_off_pvc_copy_no_url(tmp_path: Path, monkeypatch: MonkeyPatch) -> None:
    path = tmp_path / "mnemosyne-20240121.db"
    path.write_bytes(b"snapshot")
    monkeypatch.setattr(backup.settings, "off_pvc_enabled", True)
    monkeypatch.setattr(backup.settings, "off_pvc_url", "")

    assert off_pvc_copy(str(path)) is False


def test_off_pvc_copy_success(tmp_path: Path, monkeypatch: MonkeyPatch) -> None:
    path = tmp_path / "mnemosyne-20240121.db"
    path.write_bytes(b"snapshot")
    monkeypatch.setattr(backup.settings, "off_pvc_enabled", True)
    monkeypatch.setattr(backup.settings, "off_pvc_url", "http://atlas/upload")
    urlopen = Mock(return_value=Mock(__enter__=Mock(return_value=Mock()), __exit__=Mock(return_value=False)))
    monkeypatch.setattr(backup.urllib.request, "urlopen", urlopen)

    assert off_pvc_copy(str(path)) is True
    urlopen.assert_called_once()


def test_main_success(
    tmp_path: Path, sqlite_db_path: str, monkeypatch: MonkeyPatch
) -> None:
    with closing(get_connection(sqlite_db_path)) as source:
        _seed_db(source)

    monkeypatch.setattr(backup.settings, "db_path", sqlite_db_path)
    monkeypatch.setattr(backup.settings, "backup_dir", str(tmp_path / "backups"))
    monkeypatch.setattr(backup.settings, "backup_keep_days", 14)
    monkeypatch.setattr(backup.settings, "off_pvc_enabled", False)

    assert backup.main() == 0
    assert any((tmp_path / "backups").glob("mnemosyne-*.db"))


def test_main_failure(tmp_path: Path, monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setattr(backup.settings, "db_path", str(tmp_path / "nope.db"))
    monkeypatch.setattr(backup.settings, "backup_dir", str(tmp_path / "backups"))

    assert backup.main() == 1


def test_main_restore_check_success(
    tmp_path: Path, sqlite_db_path: str, monkeypatch: MonkeyPatch
) -> None:
    with closing(get_connection(sqlite_db_path)) as source:
        _seed_db(source)

    backup_dir = str(tmp_path / "backups")
    run_backup(sqlite_db_path, backup_dir, 14, now=NOW)
    monkeypatch.setattr(backup.settings, "backup_dir", backup_dir)

    assert backup.main_restore_check() == 0


def test_main_restore_check_no_backups(tmp_path: Path, monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setattr(backup.settings, "backup_dir", str(tmp_path / "empty"))

    assert backup.main_restore_check() == 1


def test_is_backup_stale_aware_non_utc() -> None:
    import zoneinfo

    est = timezone(timedelta(hours=-5))
    last_ts = (NOW - timedelta(hours=27)).astimezone(est)
    assert is_backup_stale(last_ts, now=NOW)
