import asyncio
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

import main


def test_put_item_default_dry_run_skips_low_level_write():
    with patch.object(main, "_put_item", AsyncMock(return_value={"ok": True})) as low:
        assert asyncio.run(main.put_item({"id": "a"})) is None
        low.assert_not_awaited()


def test_put_item_apply_true_calls_low_level_write():
    with patch.object(main, "_put_item", AsyncMock(return_value={"ok": True})) as low:
        assert asyncio.run(main.put_item({"id": "a"}, apply=True)) == {"ok": True}
        low.assert_awaited_once_with({"id": "a"})


def test_run_backfill_dry_run_makes_no_put_item_calls():
    with patch.object(main, "_put_item", AsyncMock()) as low:
        counts = asyncio.run(main.run_backfill([{"id": "a"}, {"id": "b"}], apply=False))
        assert counts == {"total": 2, "eligible": 2, "written": 0}
        low.assert_not_awaited()


def test_run_backfill_apply_true_writes_items():
    with patch.object(main, "_put_item", AsyncMock(return_value={"ok": True})) as low:
        counts = asyncio.run(main.run_backfill([{"id": "a"}, {"id": "b"}], apply=True))
        assert counts == {"total": 2, "eligible": 2, "written": 2}
        assert low.await_count == 2


def test_main_dry_run_prints_counts_and_exits_zero(capsys, monkeypatch):
    monkeypatch.setattr(main, "_fetch_all_items", AsyncMock(return_value=[{"id": "a"}, {"id": "b"}]))
    low = AsyncMock()
    monkeypatch.setattr(main, "_put_item", low)

    assert main.main([]) == 0
    out = capsys.readouterr().out
    assert "Total stories: 2" in out
    assert "Eligible stories: 2" in out
    assert "Writes: 0" in out
    assert "DRY RUN" in out
    low.assert_not_awaited()


def test_main_apply_flag_writes_items_and_exits_zero(capsys, monkeypatch):
    monkeypatch.setattr(main, "_fetch_all_items", AsyncMock(return_value=[{"id": "a"}]))
    low = AsyncMock(return_value={"ok": True})
    monkeypatch.setattr(main, "_put_item", low)

    assert main.main(["--apply"]) == 0
    out = capsys.readouterr().out
    assert "Writes: 1" in out
    assert "DRY RUN" not in out
    low.assert_awaited_once_with({"id": "a"})


def test_fetch_all_items_handles_dict_and_non_dict_responses():
    dynamo = AsyncMock(side_effect=[{"items": [{"id": "a"}]}, ["bad"]])
    with patch.object(main, "_call_dynamo", dynamo):
        assert asyncio.run(main._fetch_all_items("wiki")) == [{"id": "a"}]
        assert asyncio.run(main._fetch_all_items("wiki")) == []
        assert dynamo.await_count == 2


def test_delete_item_returns_true_and_false():
    dynamo = AsyncMock(side_effect=[{"deleted": True}, HTTPException(status_code=500, detail="x")])
    with patch.object(main, "_call_dynamo", dynamo):
        assert asyncio.run(main._delete_item("wiki", "a")) is True
        assert asyncio.run(main._delete_item("wiki", "a")) is False
