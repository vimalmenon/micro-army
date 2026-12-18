import importlib.util
import logging
import sqlite3
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "backfill_story_structure.py"
DRY_RUN_BANNER = "DRY RUN — no changes written"


def _load_script():
    spec = importlib.util.spec_from_file_location(
        "mnemosyne_backfill_script_fail_soft", SCRIPT
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


backfill = _load_script()


def _store(tmp_path):
    path = tmp_path / "issues.db"
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute(
            "CREATE TABLE issues (id TEXT PRIMARY KEY, title TEXT, description TEXT, parent_id TEXT)"
        )
        conn.executemany(
            "INSERT INTO issues VALUES (?, ?, ?, ?)",
            [
                ("COM-1", "Missing", "No criteria here.", "COM-9"),
                ("COM-2", "Has criteria", "## Acceptance Criteria\\n- Works", None),
            ],
        )
    return path


def _summary_records(caplog, module):
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == module.__name__ and record.levelno == logging.INFO
    ]


def test_count_helper_failure_logs_warning_and_still_prints_summaries(
    tmp_path, capsys, caplog
):
    path = _store(tmp_path)
    with (
        patch.object(
            backfill,
            "count_stories_missing_acceptance_criteria",
            side_effect=RuntimeError("acceptance count boom"),
        ),
        caplog.at_level(logging.INFO, logger=backfill.__name__),
    ):
        exit_code = backfill.main(["--db", str(path)])

    assert exit_code == 0
    assert capsys.readouterr().out.splitlines() == [
        DRY_RUN_BANNER,
        "Stories missing acceptance criteria: 0",
        "Unparented stories: 1",
    ]
    assert any(
        record.levelno == logging.WARNING
        and "Could not count acceptance criteria stories" in record.getMessage()
        and "acceptance count boom" in record.getMessage()
        for record in caplog.records
    )


def test_unparented_count_helper_failure_is_fail_soft(tmp_path, capsys, caplog):
    path = _store(tmp_path)
    with (
        patch.object(
            backfill,
            "count_unparented_stories",
            side_effect=RuntimeError("unparented boom"),
        ),
        caplog.at_level(logging.INFO, logger=backfill.__name__),
    ):
        exit_code = backfill.main(["--db", str(path)])

    assert exit_code == 0
    assert capsys.readouterr().out.splitlines() == [
        DRY_RUN_BANNER,
        "Stories missing acceptance criteria: 1",
        "Unparented stories: 0",
    ]
    assert any(
        record.levelno == logging.WARNING
        and "Could not count unparented stories" in record.getMessage()
        and "unparented boom" in record.getMessage()
        for record in caplog.records
    )


def test_dry_run_with_no_flags_exits_zero_when_count_helper_fails_soft(
    tmp_path, monkeypatch, capsys, caplog
):
    path = _store(tmp_path)
    monkeypatch.setattr(backfill, "DEFAULT_DB_PATH", str(path))
    with (
        patch.object(
            backfill,
            "count_stories_missing_acceptance_criteria",
            side_effect=ValueError("helper failed soft"),
        ),
        caplog.at_level(logging.INFO, logger=backfill.__name__),
    ):
        exit_code = backfill.main([])

    assert exit_code == 0
    assert "Stories missing acceptance criteria: 0" in capsys.readouterr().out
    assert "Unparented stories: 1" in _summary_records(caplog, backfill)[2]


def test_summary_lines_are_emitted_via_logger_info(tmp_path, capsys, caplog):
    path = _store(tmp_path)
    with caplog.at_level(logging.INFO, logger=backfill.__name__):
        exit_code = backfill.main(["--db", str(path)])

    assert exit_code == 0
    assert _summary_records(caplog, backfill) == [
        DRY_RUN_BANNER,
        "Stories missing acceptance criteria: 1",
        "Unparented stories: 1",
    ]
    assert [record.levelno for record in caplog.records] == [logging.INFO] * 3


def test_unrecoverable_setup_error_returns_nonzero(tmp_path, capsys, caplog):
    with (
        patch.object(
            backfill, "_connect", side_effect=ValueError("invalid setup state")
        ),
        caplog.at_level(logging.INFO, logger=backfill.__name__),
    ):
        exit_code = backfill.main(["--db", str(tmp_path / "issues.db")])

    assert exit_code == 1
    assert capsys.readouterr().out == ""
    assert any(
        record.levelno == logging.ERROR
        and "Backfill dry-run setup failed" in record.getMessage()
        and "invalid setup state" in record.getMessage()
        for record in caplog.records
    )


def test_missing_store_still_warns_and_exits_zero(tmp_path, capsys, caplog):
    with caplog.at_level(logging.INFO, logger=backfill.__name__):
        exit_code = backfill.main(["--db", str(tmp_path / "missing.db")])

    assert exit_code == 0
    assert capsys.readouterr().out.splitlines() == [
        DRY_RUN_BANNER,
        "Stories missing acceptance criteria: 0",
        "Unparented stories: 0",
    ]
    assert any(
        record.levelno == logging.WARNING
        and "Could not read the Mnemosyne store" in record.getMessage()
        for record in caplog.records
    )
