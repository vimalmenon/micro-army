import asyncio
import logging
from copy import deepcopy
from datetime import datetime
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

    def test_apply_writes_only_unparented_ids(self, async_mock_store, monkeypatch):
        stories = [
            {"app": "story", "id": "S-1", "parent": None},
            {"app": "story", "id": "S-2", "parent": "MAIN-1"},
            {"app": "story", "id": "S-3", "parent": ""},
            {"app": "story", "id": "S-4", "parent": "MAIN-4"},
            {"app": "story", "id": "S-5"},
        ]
        monkeypatch.setattr(main.dynamo, "update_item", async_mock_store.update_item)

        count = _run_async_entrypoint(
            main.apply_unparented_stories_backfill, apply=True, stories=stories
        )

        assert count == 3
        assert async_mock_store.update_item.await_count == 3
        calls = async_mock_store.update_item.await_args_list
        ids = [call.kwargs["key"]["id"] for call in calls]
        assert ids == ["S-1", "S-3", "S-5"]
        for parented in ("S-2", "S-4"):
            assert parented not in str(calls)
        for call in calls:
            assert call.kwargs["key"]["app"] == "story"
            assert datetime.fromisoformat(
                call.kwargs["expression_attr_values"][":updated_at"]
            )
            assert "acceptance_criteria" in call.kwargs["update_expression"]

    def test_skip_parent_branch_makes_zero_update_item_calls(
        self, async_mock_store, monkeypatch
    ):
        stories = [
            {"app": "story", "id": "S-P1", "parent": "MAIN-1"},
            {"app": "story", "id": "S-P2", "parent": "TOP"},
        ]
        monkeypatch.setattr(main.dynamo, "update_item", async_mock_store.update_item)

        count = _run_async_entrypoint(
            main.apply_unparented_stories_backfill, apply=True, stories=stories
        )

        assert count == 0
        assert async_mock_store.update_item.await_count == 0
        assert async_mock_store.update_item.await_args_list == []

    def test_dry_run_without_apply_makes_zero_writes_and_no_mutation(
        self, async_mock_store, monkeypatch, capsys
    ):
        stories = [
            {"app": "story", "id": "S-1", "acceptance_criteria": "", "parent": None},
            {"app": "story", "id": "S-2", "parent": ""},
        ]
        snapshot = deepcopy(stories)
        monkeypatch.setattr(main.dynamo, "update_item", async_mock_store.update_item)
        monkeypatch.setattr(
            main.dynamo, "query", MagicMock(return_value=[deepcopy(s) for s in snapshot])
        )

        count = _run_async_entrypoint(
            main.apply_unparented_stories_backfill, apply=False, stories=stories
        )

        assert count == 0
        assert async_mock_store.update_item.await_count == 0
        assert stories == snapshot

        rc = main.main([])
        out = capsys.readouterr().out

        assert rc == 0
        assert "DRY RUN" in out
        assert async_mock_store.update_item.await_count == 0
        assert stories == snapshot
        assert async_mock_store.update_item.await_args_list == []

    def test_second_apply_run_performs_zero_writes_against_same_store(
        self, unparented_backfill_store, monkeypatch
    ):
        stories = [
            {"app": "story", "id": "S-1", "parent": None, "acceptance_criteria": ""},
            {
                "app": "story",
                "id": "S-2",
                "parent": "MAIN-1",
                "acceptance_criteria": "",
            },
            {"app": "story", "id": "S-3", "parent": "", "acceptance_criteria": None},
        ]
        by_id = {story["id"]: story for story in stories}

        async def persist_update(
            table_name, *, key, update_expression, expression_attr_values
        ):
            story = by_id[key["id"]]
            story["acceptance_criteria"] = expression_attr_values[":criteria"]
            story["updated_at"] = expression_attr_values[":updated_at"]
            return {"Attributes": story}

        store = unparented_backfill_store
        store.update_item = AsyncMock(side_effect=persist_update)
        store.query = MagicMock(return_value=stories)
        monkeypatch.setattr(main.dynamo, "update_item", store.update_item)
        monkeypatch.setattr(main.dynamo, "query", store.query)

        first_run = _run_async_entrypoint(
            main.apply_unparented_stories_backfill, apply=True
        )

        assert first_run == 2
        assert store.update_item.await_count == 2
        assert store.update_item.await_args_list[0].kwargs["key"] == {
            "app": "story",
            "id": "S-1",
        }
        assert store.update_item.await_args_list[1].kwargs["key"] == {
            "app": "story",
            "id": "S-3",
        }

        store.update_item.reset_mock()

        second_run = _run_async_entrypoint(
            main.apply_unparented_stories_backfill, apply=True
        )

        assert second_run == 0
        assert store.update_item.await_count == 0
        assert store.update_item.await_args_list == []
        assert (
            by_id["S-1"]["acceptance_criteria"] == "Acceptance criteria to be defined."
        )
        assert (
            by_id["S-3"]["acceptance_criteria"] == "Acceptance criteria to be defined."
        )
        assert "updated_at" not in by_id["S-2"]
        assert store.query.call_count == 2

    def test_unparented_write_failure_logs_error_and_continues_remaining(
        self, async_mock_store, monkeypatch, caplog
    ):
        stories = [
            {"app": "story", "id": "S-1", "parent": None},
            {"app": "story", "id": "S-2", "parent": None},
        ]
        async_mock_store.update_item = AsyncMock(
            side_effect=[RuntimeError("boom"), {"Attributes": {}}]
        )
        monkeypatch.setattr(main.dynamo, "update_item", async_mock_store.update_item)

        with caplog.at_level(logging.ERROR, logger="main"):
            count = _run_async_entrypoint(
                main.apply_unparented_stories_backfill, apply=True, stories=stories
            )

        assert count == 1
        assert async_mock_store.update_item.await_count == 2
        calls = async_mock_store.update_item.await_args_list
        ids = [call.kwargs["key"]["id"] for call in calls]
        assert ids == ["S-1", "S-2"]
        assert "Failed unparented backfill update for S-1: boom" in caplog.text
