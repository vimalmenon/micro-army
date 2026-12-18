import asyncio
from unittest.mock import AsyncMock, MagicMock

import main


def _run_async_entrypoint(entrypoint, *args, **kwargs):
    """Run an async backfill entrypoint from a synchronous test."""
    return asyncio.run(entrypoint(*args, **kwargs))


class TestUnparentedBackfillWriteHarness:
    def test_conftest_fixture_exposes_asyncmock_update_item(self, async_mock_store):
        assert isinstance(async_mock_store.update_item, AsyncMock)
        assert callable(async_mock_store.query)

    def test_store_aliases_share_the_async_mock_store(
        self, async_mock_store, mock_store, unparented_backfill_store
    ):
        assert mock_store is unparented_backfill_store is async_mock_store
        assert isinstance(mock_store.update_item, AsyncMock)
        assert isinstance(unparented_backfill_store.update_item, AsyncMock)

    def test_helper_invokes_async_entrypoint_with_bare_asyncio_run(self):
        async def entrypoint(value):
            return f"processed:{value}"

        assert _run_async_entrypoint(entrypoint, "S-1") == "processed:S-1"

    def test_helper_runs_main_apply_entrypoint_dry_run(self):
        result = _run_async_entrypoint(main.apply_backfill_updates, apply=False, stories=[])
        assert result == 0

    def test_helper_runs_main_apply_entrypoint_with_async_mock_store(
        self, async_mock_store, monkeypatch
    ):
        monkeypatch.setattr(main.dynamo, "update_item", async_mock_store.update_item)
        monkeypatch.setattr(
            main.dynamo,
            "query",
            MagicMock(return_value=[{"app": "story", "id": "S-1", "acceptance_criteria": ""}]),
        )

        result = _run_async_entrypoint(main.apply_backfill_updates, apply=True)
        assert result == 1
        assert async_mock_store.update_item.await_count == 1
