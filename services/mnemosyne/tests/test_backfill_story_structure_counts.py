import importlib.util
import inspect
import logging
import sqlite3
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "backfill_story_structure.py"


def _load_script():
    spec = importlib.util.spec_from_file_location(
        "mnemosyne_backfill_story_structure", SCRIPT
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


backfill = _load_script()


def _store(tmp_path):
    path = tmp_path / "issues.db"
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE issues (id TEXT PRIMARY KEY, title TEXT, description TEXT)"
    )
    conn.executemany(
        "INSERT INTO issues (id, title, description) VALUES (?, ?, ?)",
        [
            ("COM-1", "Missing", "No criteria here."),
            ("COM-2", "Has criteria", "## Acceptance Criteria\n- Works"),
            ("COM-3", "Numbered criteria", "## 2. Acceptance Criteria\n- Works"),
        ],
    )
    conn.commit()
    conn.close()
    return path


def test_helper_is_annotated_with_docstring_and_counts_missing():
    helper = backfill.count_stories_missing_acceptance_criteria
    signature = inspect.signature(helper)

    assert helper.__doc__ and helper.__doc__.strip()
    assert "conn" in signature.parameters
    assert signature.parameters["conn"].annotation is not inspect.Parameter.empty
    assert signature.return_annotation is not inspect.Signature.empty

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute(
        "CREATE TABLE issues (id TEXT PRIMARY KEY, title TEXT, description TEXT)"
    )
    conn.executemany(
        "INSERT INTO issues VALUES (?, ?, ?)",
        [
            ("COM-1", "Missing", ""),
            ("COM-2", "Has heading", "## Acceptance Criteria\n- one"),
            ("COM-3", "Numbered", "## 2. Acceptance Criteria\n- two"),
        ],
    )

    assert backfill.count_stories_missing_acceptance_criteria(conn) == 1


def test_helper_uses_select_only_and_returns_zero_on_empty_store():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute(
        "CREATE TABLE issues (id TEXT PRIMARY KEY, title TEXT, description TEXT)"
    )
    statements = []
    conn.set_trace_callback(statements.append)

    assert backfill.count_stories_missing_acceptance_criteria(conn) == 0
    assert statements
    assert all(
        statement.lstrip().upper().startswith("SELECT") for statement in statements
    )


def test_main_dry_run_prints_and_logs_count_line(tmp_path, capsys, caplog):
    db_path = _store(tmp_path)

    with caplog.at_level(logging.INFO):
        exit_code = backfill.main(["--db", str(db_path)])

    assert exit_code == 0
    assert "Stories missing acceptance criteria: 1" in capsys.readouterr().out
    assert any(
        "Stories missing acceptance criteria: 1" in record.getMessage()
        for record in caplog.records
    )


def test_main_empty_store_prints_zero(tmp_path, capsys):
    db_path = tmp_path / "empty.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE issues (id TEXT PRIMARY KEY, title TEXT, description TEXT)"
    )
    conn.commit()
    conn.close()

    assert backfill.main(["--db", str(db_path)]) == 0
    assert "Stories missing acceptance criteria: 0" in capsys.readouterr().out
