import asyncio
import logging
from unittest.mock import AsyncMock, call, patch

import main


def test_run_batch_catches_multiple_record_failures_increments_counter_and_continues(
    caplog,
):
    startup = AsyncMock(return_value={"status": "ok"})
    processor = AsyncMock(
        side_effect=[
            RuntimeError("boom one"),
            {"ok": 2},
            ValueError("boom three"),
            {"ok": 4},
        ]
    )
    records = [{"id": "1"}, {"id": "2"}, {"id": "3"}, {"id": "4"}]

    put = AsyncMock()
    with patch.object(main, "_put_item", new=put), caplog.at_level(
        logging.ERROR, logger=main.__name__
    ):
        result = asyncio.run(main.run_batch(records, processor, startup_check=startup))

    assert result == {"processed": 2, "failed": 2}
    assert processor.await_args_list == [call(record) for record in records]
    error_records = [
        r
        for r in caplog.records
        if r.name == main.__name__ and r.levelno == logging.ERROR
    ]
    assert len(error_records) == 2
    messages = [r.getMessage() for r in error_records]
    assert any("Failed to process record: boom one" in m for m in messages)
    assert any("Failed to process record: boom three" in m for m in messages)
    put.assert_not_awaited()


def test_run_batch_all_failures_counts_each_failure_and_logs_error(caplog):
    startup = AsyncMock(return_value={"status": "ok"})
    processor = AsyncMock(
        side_effect=[
            TimeoutError("slow one"),
            RuntimeError("bad two"),
            KeyError("missing three"),
        ]
    )
    records = [{"id": "1"}, {"id": "2"}, {"id": "3"}]

    put = AsyncMock()
    with patch.object(main, "_put_item", new=put), caplog.at_level(
        logging.ERROR, logger=main.__name__
    ):
        result = asyncio.run(main.run_batch(records, processor, startup_check=startup))

    assert result == {"processed": 0, "failed": 3}
    assert processor.await_count == 3
    error_records = [
        r
        for r in caplog.records
        if r.name == main.__name__ and r.levelno == logging.ERROR
    ]
    assert len(error_records) == 3
    messages = "\n".join(r.getMessage() for r in error_records)
    assert "slow one" in messages
    assert "bad two" in messages
    assert "missing three" in messages
    put.assert_not_awaited()


def test_run_batch_success_only_has_zero_failed_no_error_logs(caplog):
    startup = AsyncMock(return_value={"status": "ok"})
    processor = AsyncMock(return_value={"ok": True})
    records = [{"id": "1"}, {"id": "2"}]

    put = AsyncMock()
    with patch.object(main, "_put_item", new=put), caplog.at_level(
        logging.ERROR, logger=main.__name__
    ):
        result = asyncio.run(main.run_batch(records, processor, startup_check=startup))

    assert result == {"processed": 2, "failed": 0}
    assert not any(
        r.name == main.__name__ and r.levelno == logging.ERROR for r in caplog.records
    )
    put.assert_not_awaited()
