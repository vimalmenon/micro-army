import asyncio
from unittest.mock import AsyncMock, patch

import pytest

import main as athena_main


def test_logger_info_called_once_per_successful_put_item_with_story_id():
    low = AsyncMock(return_value={"item": {"ok": True}})
    with patch.object(athena_main, "_put_item", low), patch.object(athena_main.logger, "info") as info:
        r1 = asyncio.run(athena_main.put_item({"app": "wiki", "id": "S-1"}, apply=True))
        r2 = asyncio.run(athena_main.put_item({"app": "wiki", "id": "S-2"}, apply=True))

    assert r1 == r2 == {"item": {"ok": True}}
    assert low.await_count == 2
    assert info.call_count == 2
    rendered = [(c.args[0] % tuple(c.args[1:])) if c.args else "" for c in info.call_args_list]
    assert any("S-1" in m for m in rendered) and any("S-2" in m for m in rendered)


def test_run_backfill_apply_logger_info_count_equals_successful_writes():
    low = AsyncMock(return_value={"ok": True})
    with patch.object(athena_main, "_put_item", low), patch.object(athena_main.logger, "info") as info:
        counts = asyncio.run(
            athena_main.run_backfill([{"app": "wiki", "id": "A-1"}, {"app": "wiki", "id": "A-2"}], apply=True)
        )

    assert counts["written"] == 2
    assert low.await_count == 2
    assert info.call_count == 2
    rendered = [(c.args[0] % tuple(c.args[1:])) if c.args else "" for c in info.call_args_list]
    assert any("A-1" in m for m in rendered) and any("A-2" in m for m in rendered)


def test_no_logger_info_call_on_put_item_failure_via_pytest_raises():
    low = AsyncMock(side_effect=RuntimeError("dynamo write failed"))
    with patch.object(athena_main, "_put_item", low), patch.object(athena_main.logger, "info") as info:
        with pytest.raises(RuntimeError, match="dynamo write failed"):
            asyncio.run(athena_main.put_item({"app": "wiki", "id": "FAIL-1"}, apply=True))

    assert info.call_count == 0
    low.assert_awaited_once()


def test_run_backfill_apply_failure_propagates_and_logs_no_success_info():
    low = AsyncMock(side_effect=RuntimeError("dynamo write failed"))
    with patch.object(athena_main, "_put_item", low), patch.object(athena_main.logger, "info") as info:
        with pytest.raises(RuntimeError, match="dynamo write failed"):
            asyncio.run(athena_main.run_backfill([{"id": "FAIL-1"}], apply=True))

    assert info.call_count == 0
    low.assert_awaited_once()
