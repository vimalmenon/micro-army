import importlib.util
import inspect
import logging
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = REPO_ROOT / "services/mnemosyne/scripts/backfill_story_structure.py"
DRY_RUN_BANNER = "DRY RUN — no changes written"


@pytest.fixture(scope="module")
def scaffold():
    spec = importlib.util.spec_from_file_location("backfill_script_scaffold", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def store_path(tmp_path):
    path = tmp_path / "mnemosyne#1.db"
    with closing(sqlite3.connect(path)) as store, store:
        store.execute("CREATE TABLE issues (description TEXT)")
        store.executemany(
            "INSERT INTO issues VALUES (?)",
            [("No criteria here.",), ("## Acceptance Criteria\n- Works",)],
        )
    return path


def test_scaffold_is_documented_and_main_is_annotated(scaffold):
    assert scaffold.__doc__
    signature = inspect.signature(scaffold.main)
    assert signature.return_annotation is int
    assert signature.parameters["argv"].annotation is not inspect.Parameter.empty


def test_readonly_store_allows_reads_but_rejects_writes(scaffold, store_path):
    with closing(scaffold.open_readonly_store(str(store_path))) as store:
        assert scaffold.count_stories_missing_acceptance_criteria(store) == 1
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            store.execute("INSERT INTO issues VALUES ('Another issue')")


def test_readonly_store_uses_sqlite_uri(scaffold, monkeypatch):
    connect = Mock()
    monkeypatch.setattr(scaffold.sqlite3, "connect", connect)

    assert scaffold.open_readonly_store("/tmp/x.db") is connect.return_value
    connect.assert_called_once()
    (uri,) = connect.call_args.args
    assert uri.startswith("file:")
    assert uri.endswith("?mode=ro")
    assert connect.call_args.kwargs["uri"] is True


def test_main_prints_banner_and_count(scaffold, store_path, monkeypatch, capsys, caplog):
    monkeypatch.setattr(scaffold, "DEFAULT_DB_PATH", str(store_path))

    with caplog.at_level(logging.INFO):
        assert scaffold.main([]) == 0

    lines = [
        DRY_RUN_BANNER,
        "Stories missing acceptance criteria: 1",
        "Unparented stories: 0",
    ]
    assert capsys.readouterr().out.splitlines() == lines
    assert caplog.record_tuples == [
        (scaffold.__name__, logging.INFO, line) for line in lines
    ]


def test_main_warns_when_count_query_fails(scaffold, tmp_path, capsys, caplog):
    path = tmp_path / "no-issues.db"
    with closing(sqlite3.connect(path)):
        pass

    assert scaffold.main(["--db", str(path)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        DRY_RUN_BANNER,
        "Stories missing acceptance criteria: 0",
        "Unparented stories: 0",
    ]
    assert "no such table: issues" in caplog.text


def test_script_succeeds_without_creating_missing_store(tmp_path):
    missing_path = tmp_path / "missing#1.db"
    result = subprocess.run(
        [sys.executable, str(SCRIPT_PATH)],
        cwd=REPO_ROOT,
        env={**os.environ, "MNEMOSYNE_DB_PATH": str(missing_path)},
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        DRY_RUN_BANNER,
        "Stories missing acceptance criteria: 0",
        "Unparented stories: 0",
    ]
    assert "Could not read the Mnemosyne store" in result.stderr
    assert not list(tmp_path.iterdir())


def test_script_has_no_mutation_tokens():
    source = SCRIPT_PATH.read_text(encoding="utf-8").lower()
    for token in (
        ".commit(",
        "put_item",
        "insert ",
        "update ",
        "delete ",
        ".write(",
        ".write_text(",
        ".write_bytes(",
    ):
        assert token not in source
