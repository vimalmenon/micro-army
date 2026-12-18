import importlib.util
import inspect
import logging
import sqlite3
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "backfill_story_structure.py"


def _load_script():
    spec = importlib.util.spec_from_file_location(
        "mnemosyne_backfill_story_structure_unparented", SCRIPT
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


backfill = _load_script()


def _conn_with_rows(rows):
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute(
        "CREATE TABLE issues ("
        "id TEXT PRIMARY KEY, title TEXT, description TEXT, parent_id TEXT)"
    )
    conn.executemany(
        "INSERT INTO issues (id, title, description, parent_id) VALUES (?, ?, ?, ?)",
        rows,
    )
    return conn


def test_helper_is_annotated_with_docstring_and_counts_unparented():
    helper = backfill.count_unparented_stories
    signature = inspect.signature(helper)

    assert helper.__doc__ and helper.__doc__.strip()
    assert "conn" in signature.parameters
    assert signature.parameters["conn"].annotation is not inspect.Parameter.empty
    assert signature.return_annotation is not inspect.Signature.empty

    conn = _conn_with_rows(
        [
            ("COM-1", "Parented", "## Acceptance Criteria", "MAIN"),
            ("COM-2", "No parent", "## Acceptance Criteria", None),
            ("COM-3", "Blank parent", "## Acceptance Criteria", " "),
        ]
    )

    assert backfill.count_unparented_stories(conn) == 2


def test_helper_uses_select_only_and_returns_zero_on_empty_store():
    conn = _conn_with_rows([])
    statements = []
    conn.set_trace_callback(statements.append)

    assert backfill.count_unparented_stories(conn) == 0
    assert statements
    assert all(
        statement.lstrip().upper().startswith("SELECT") for statement in statements
    )


def test_main_dry_run_prints_and_logs_unparented_count_line(tmp_path, capsys, caplog):
    db_path = tmp_path / "issues.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE issues ("
        "id TEXT PRIMARY KEY, title TEXT, description TEXT, parent_id TEXT)"
    )
    conn.executemany(
        "INSERT INTO issues VALUES (?, ?, ?, ?)",
        [
            ("COM-1", "Parented", "## Acceptance Criteria", "MAIN"),
            ("COM-2", "Orphan", "## Acceptance Criteria", None),
            ("COM-3", "Missing criteria", "", None),
        ],
    )
    conn.commit()
    conn.close()

    with caplog.at_level(logging.INFO):
        exit_code = backfill.main(["--db", str(db_path)])

    assert exit_code == 0
    output = capsys.readouterr().out
    assert "Stories missing acceptance criteria: 1" in output
    assert "Unparented stories: 2" in output
    assert any(
        "Unparented stories: 2" in record.getMessage() for record in caplog.records
    )


def test_main_empty_store_prints_zero_unparented(tmp_path, capsys):
    db_path = tmp_path / "empty.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE issues ("
        "id TEXT PRIMARY KEY, title TEXT, description TEXT, parent_id TEXT)"
    )
    conn.commit()
    conn.close()

    assert backfill.main(["--db", str(db_path)]) == 0
    assert "Unparented stories: 0" in capsys.readouterr().out
