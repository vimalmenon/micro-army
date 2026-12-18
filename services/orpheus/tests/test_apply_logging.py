import asyncio
import logging
from unittest.mock import AsyncMock, patch

import main


def test_apply_success_logs_info_once_per_record_with_story_key(caplog):
    startup = AsyncMock(return_value={"status": "ok"})
    put_item = AsyncMock(return_value={"ok": True})
    records = [
        {"app": "story", "id": "r1"},
        {"app": "story", "identifier": "S-2", "id": "r2"},
    ]
    with patch.object(main, "_put_item", new=put_item), caplog.at_level(
        logging.INFO, logger=main.__name__
    ):
        result = asyncio.run(main.run_batch(records, startup_check=startup, apply=True))

    assert result == {"processed": 2, "failed": 0}
    assert put_item.await_count == len(records)
    info_records = [
        r
        for r in caplog.records
        if r.name == main.__name__ and r.levelno == logging.INFO
    ]
    assert len(info_records) == 2
    messages = [r.getMessage() for r in info_records]
    assert any("story/r1" in message for message in messages)
    assert any("story/S-2" in message for message in messages)


def test_apply_failure_logs_error_only_and_no_info_for_failed_record(caplog):
    startup = AsyncMock(return_value={"status": "ok"})
    put_item = AsyncMock(side_effect=[RuntimeError("clio boom"), {"ok": True}])
    records = [
        {"app": "story", "id": "r1"},
        {"app": "story", "identifier": "S-2", "id": "r2"},
    ]
    with patch.object(main, "_put_item", new=put_item), caplog.at_level(
        logging.INFO, logger=main.__name__
    ):
        result = asyncio.run(main.run_batch(records, startup_check=startup, apply=True))

    assert result == {"processed": 1, "failed": 1}
    assert put_item.await_count == len(records)
    info_records = [
        r
        for r in caplog.records
        if r.name == main.__name__ and r.levelno == logging.INFO
    ]
    assert len(info_records) == 1
    assert "story/S-2" in info_records[0].getMessage()
    assert "r1" not in info_records[0].getMessage()
    error_records = [
        r
        for r in caplog.records
        if r.name == main.__name__ and r.levelno == logging.ERROR
    ]
    assert len(error_records) == 1
    assert "clio boom" in error_records[0].getMessage()


def test_dry_run_apply_false_logs_no_apply_info(caplog):
    startup = AsyncMock(return_value={"status": "ok"})
    put_item = AsyncMock()
    records = [
        {"app": "story", "id": "r1"},
        {"app": "story", "identifier": "S-2", "id": "r2"},
    ]
    with patch.object(main, "_put_item", new=put_item), caplog.at_level(
        logging.INFO, logger=main.__name__
    ):
        result = asyncio.run(
            main.run_batch(records, startup_check=startup, apply=False)
        )

    assert result == {"processed": 2, "failed": 0}
    put_item.assert_not_awaited()
    assert not [
        r
        for r in caplog.records
        if r.name == main.__name__ and r.levelno == logging.INFO
    ]
