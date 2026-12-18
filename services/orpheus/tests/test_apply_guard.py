import asyncio
import logging
from unittest.mock import AsyncMock, patch

import main


def test_run_batch_dry_run_skips_put_item_prints_counts_and_returns_summary(capsys):
    startup = AsyncMock(return_value={"status": "ok"})
    put = AsyncMock()
    with patch.object(main, "_put_item", new=put):
        result = asyncio.run(
            main.run_batch(
                [{"id": "r1"}, {"id": "r2"}], startup_check=startup, apply=False
            )
        )

    assert result == {"processed": 2, "failed": 0}
    put.assert_not_awaited()
    assert capsys.readouterr().out.splitlines() == ["DRY RUN — processed=2 failed=0"]


def test_run_batch_apply_true_writes_each_record_via_put_item():
    startup = AsyncMock(return_value={"status": "ok"})
    put = AsyncMock(return_value={"ok": True})
    records = [{"app": "story", "id": "r1"}, {"app": "story", "id": "r2"}]
    with patch.object(main, "_put_item", new=put):
        result = asyncio.run(main.run_batch(records, startup_check=startup, apply=True))

    assert result == {"processed": 2, "failed": 0}
    assert put.await_count == len(records)
    assert [call.args[0] for call in put.await_args_list] == records


def test_run_batch_apply_failure_logs_increments_failed_and_continues(caplog):
    startup = AsyncMock(return_value={"status": "ok"})
    put = AsyncMock(side_effect=[RuntimeError("clio boom"), {"ok": True}])
    records = [{"app": "story", "id": "r1"}, {"app": "story", "id": "r2"}]
    with patch.object(main, "_put_item", new=put):
        with caplog.at_level(logging.ERROR, logger=main.__name__):
            result = asyncio.run(
                main.run_batch(records, startup_check=startup, apply=True)
            )

    assert result == {"processed": 1, "failed": 1}
    assert put.await_count == len(records)
    assert "Failed to process record: clio boom" in caplog.messages


def test_main_dry_run_without_apply_exits_zero_prints_counts_and_skips_put_item(
    capsys, monkeypatch
):
    startup = AsyncMock(return_value={"status": "ok"})
    monkeypatch.setattr(main, "build_clio_startup_check", startup)
    put = AsyncMock()
    with patch.object(main, "_put_item", new=put):
        rc = main.main([], records=[{"id": "1"}], processor=None)

    assert rc == 0
    put.assert_not_awaited()
    assert capsys.readouterr().out.splitlines() == ["DRY RUN — processed=1 failed=0"]


def test_main_apply_flag_writes_records_via_put_item(capsys, monkeypatch):
    startup = AsyncMock(return_value={"status": "ok"})
    monkeypatch.setattr(main, "build_clio_startup_check", startup)
    put = AsyncMock(return_value={"ok": True})
    records = [{"app": "story", "id": "1"}, {"app": "story", "id": "2"}]
    with patch.object(main, "_put_item", new=put):
        rc = main.main(["--apply"], records=records)

    assert rc == 0
    assert put.await_count == len(records)
    assert "DRY RUN" not in capsys.readouterr().out


def test_main_no_records_dry_run_exits_zero_prints_counts(monkeypatch, capsys):
    startup = AsyncMock(return_value={"status": "ok"})
    monkeypatch.setattr(main, "build_clio_startup_check", startup)
    put = AsyncMock()
    with patch.object(main, "_put_item", new=put):
        rc = main.main([])

    assert rc == 0
    put.assert_not_awaited()
    assert capsys.readouterr().out.splitlines() == ["DRY RUN — processed=0 failed=0"]


def test_parser_apply_flag_defaults_false():
    parser = main.build_parser()

    assert parser.parse_args([]).apply is False
    assert parser.parse_args(["--apply"]).apply is True
