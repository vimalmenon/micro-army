import asyncio
import logging
from unittest.mock import AsyncMock

import main
import pytest


async def process_record(record):
    return {"ok": int(record["id"])}


@pytest.mark.parametrize(
    ("summary", "expected"),
    [
        ({"processed": 0, "failed": 0}, 1),
        ({"processed": 0, "failed": 3}, 1),
        ({"processed": 1, "failed": 2}, 0),
        ({"processed": 3, "failed": 0}, 0),
        ({"processed": 1, "failed": 0}, 0),
        ({}, 1),
    ],
)
def test_build_batch_exit_status_nonzero_only_when_zero_success(summary, expected):
    assert main.build_batch_exit_status(summary) == expected


def test_run_batch_with_exit_returns_zero_when_some_records_succeed():
    startup = AsyncMock(return_value={"status": "ok"})
    processor = AsyncMock(side_effect=[{"ok": 1}, RuntimeError("bad record")])
    records = [{"id": "1"}, {"id": "2"}]

    result = asyncio.run(
        main.run_batch_with_exit(records, processor, startup_check=startup)
    )

    assert result == 0
    startup.assert_awaited_once()
    assert processor.await_count == 2


def test_run_batch_with_exit_returns_nonzero_when_zero_records_succeed():
    startup = AsyncMock(return_value={"status": "ok"})
    processor = AsyncMock(side_effect=[RuntimeError("a"), RuntimeError("b")])
    records = [{"id": "1"}, {"id": "2"}]

    result = asyncio.run(
        main.run_batch_with_exit(records, processor, startup_check=startup)
    )
    empty_result = asyncio.run(
        main.run_batch_with_exit([], processor, startup_check=startup)
    )

    assert result == empty_result == 1


def test_per_record_failures_alone_exit_zero_with_partial_success(caplog):
    startup = AsyncMock(return_value={"status": "ok"})
    processor = AsyncMock(side_effect=[{"ok": 1}, RuntimeError("bad record"), {"ok": 3}])
    records = [{"id": "1"}, {"id": "2"}, {"id": "3"}]

    with caplog.at_level(logging.ERROR, logger=main.__name__):
        result = asyncio.run(
            main.run_batch_with_exit(records, processor, startup_check=startup)
        )

    assert result == 0
    errors = [
        entry.getMessage() for entry in caplog.records if entry.levelno == logging.ERROR
    ]
    assert errors == ["Failed to process record: bad record"]
    assert main.build_batch_exit_status({"processed": 2, "failed": 1}) == 0


def test_main_uses_counters_when_records_provided(monkeypatch, caplog):
    startup = AsyncMock(return_value={"status": "ok"})
    monkeypatch.setattr(main, "build_clio_startup_check", startup)
    records = [{"id": "1"}]
    processor = AsyncMock(wraps=process_record)
    processor2 = AsyncMock(side_effect=RuntimeError("fail"))

    with caplog.at_level(logging.INFO, logger=main.__name__):
        assert main.main([], records=records, processor=processor) == 0
        assert main.main([], records=records, processor=processor2) == 1
        assert main.main([]) == 0

    assert startup.await_count == 3
    assert "batch finished: processed=1 failed=0 exit=0" in caplog.messages
    assert "batch finished: processed=0 failed=1 exit=1" in caplog.messages
