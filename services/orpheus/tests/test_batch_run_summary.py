import asyncio
import logging
from unittest.mock import AsyncMock

import main


def _main_messages(caplog):
    return [
        record.getMessage() for record in caplog.records if record.name == main.__name__
    ]


def test_build_run_summary_message_formats_success_and_failure_counts():
    assert main.build_run_summary_message(3, 4) == "run summary: success=3 failed=4"
    assert main.build_run_summary_message(0, 0) == "run summary: success=0 failed=0"


def test_run_batch_with_exit_logs_final_summary_with_success_and_failure_counts(caplog):
    startup = AsyncMock(return_value={"status": "ok"})
    processor = AsyncMock(
        side_effect=[{"ok": 1}, RuntimeError("bad record"), {"ok": 3}]
    )
    records = [{"id": "1"}, {"id": "2"}, {"id": "3"}]

    with caplog.at_level(logging.INFO, logger=main.__name__):
        exit_code = asyncio.run(
            main.run_batch_with_exit(records, processor, startup_check=startup)
        )

    assert exit_code == 0
    messages = _main_messages(caplog)
    assert "batch finished: processed=2 failed=1 exit=0" in messages
    assert messages[-1] == "run summary: success=2 failed=1"


def test_run_summary_is_last_logged_line_when_all_records_fail(caplog):
    startup = AsyncMock(return_value={"status": "ok"})
    processor = AsyncMock(side_effect=[RuntimeError("a"), RuntimeError("b")])
    records = [{"id": "1"}, {"id": "2"}]

    with caplog.at_level(logging.INFO, logger=main.__name__):
        exit_code = asyncio.run(
            main.run_batch_with_exit(records, processor, startup_check=startup)
        )

    assert exit_code == 1
    assert _main_messages(caplog)[-1] == "run summary: success=0 failed=2"


def test_main_logs_final_summary_for_batch_records(monkeypatch, caplog):
    startup = AsyncMock(return_value={"status": "ok"})
    monkeypatch.setattr(main, "build_clio_startup_check", startup)
    records = [{"id": "1"}, {"id": "2"}]
    processor = AsyncMock(side_effect=[{"ok": 1}, RuntimeError("fail")])

    with caplog.at_level(logging.INFO, logger=main.__name__):
        exit_code = main.main([], records=records, processor=processor)

    assert exit_code == 0
    assert _main_messages(caplog)[-1] == "run summary: success=1 failed=1"


def test_main_logs_final_summary_when_no_records(monkeypatch, caplog):
    startup = AsyncMock(return_value={"status": "ok"})
    monkeypatch.setattr(main, "build_clio_startup_check", startup)

    with caplog.at_level(logging.INFO, logger=main.__name__):
        exit_code = main.main([])

    assert exit_code == 0
    assert _main_messages(caplog)[-1] == "run summary: success=0 failed=0"
