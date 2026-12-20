import asyncio
import logging
from unittest.mock import AsyncMock, MagicMock

import main


def _store(children):
    store = MagicMock()
    store.query = AsyncMock(return_value=children)
    store.update_item = AsyncMock(return_value={"Attributes": {}})
    return store


def test_terminal_story_sets_started_at_to_min_started_child(monkeypatch):
    store = _store(
        [
            {
                "app": "story",
                "id": "CHILD-1",
                "parent": "COM-100",
                "started_at": "2026-12-18T10:00:00+00:00",
            },
            {
                "app": "story",
                "id": "CHILD-2",
                "parent": "COM-100",
                "started_at": "2026-12-17T09:00:00+00:00",
            },
            {
                "app": "story",
                "id": "CHILD-3",
                "parent": "COM-100",
                "started_at": None,
            },
            {
                "app": "story",
                "id": "OTHER-PARENT",
                "parent": "COM-999",
                "started_at": "2026-01-01T00:00:00+00:00",
            },
        ]
    )
    monkeypatch.setattr(main, "dynamo", store)
    story = {
        "app": "story",
        "id": "COM-100",
        "identifier": "COM-100",
        "state": "Done",
        "started_at": None,
    }

    result = asyncio.run(main.backfill_terminal_started_at(story))

    assert result is story
    assert story["started_at"] == "2026-12-17T09:00:00+00:00"
    store.query.assert_awaited_once_with(
        main.settings.dynamo_table_name,
        key_condition_expression="app = :app",
        expression_attr_values={":app": "story"},
    )
    store.update_item.assert_awaited_once()
    args, kwargs = store.update_item.await_args
    assert args[0] == main.settings.dynamo_table_name
    assert kwargs["key"] == {"app": "story", "id": "COM-100"}
    assert kwargs["update_expression"] == "SET started_at = :started_at"
    assert kwargs["expression_attr_values"] == {
        ":started_at": "2026-12-17T09:00:00+00:00"
    }


def test_existing_non_null_started_at_is_not_overwritten(monkeypatch):
    store = _store(
        [
            {
                "app": "story",
                "id": "CHILD-1",
                "parent": "COM-100",
                "started_at": "2026-12-01T00:00:00+00:00",
            }
        ]
    )
    monkeypatch.setattr(main, "dynamo", store)
    story = {
        "app": "story",
        "id": "COM-100",
        "identifier": "COM-100",
        "state": "Done",
        "started_at": "2026-12-15T00:00:00+00:00",
    }

    result = asyncio.run(main.backfill_terminal_started_at(story))

    assert result is story
    assert story["started_at"] == "2026-12-15T00:00:00+00:00"
    store.query.assert_not_awaited()
    store.update_item.assert_not_awaited()


def test_no_started_children_leaves_started_at_null(monkeypatch):
    store = _store(
        [
            {"app": "story", "id": "CHILD-1", "parent": "COM-100", "started_at": None},
            {"app": "story", "id": "CHILD-2", "parent": "COM-100", "started_at": ""},
        ]
    )
    monkeypatch.setattr(main, "dynamo", store)
    story = {
        "app": "story",
        "id": "COM-100",
        "identifier": "COM-100",
        "state": "Done",
        "started_at": None,
    }

    result = asyncio.run(main.backfill_terminal_started_at(story))

    assert result is story
    assert story["started_at"] is None
    store.query.assert_awaited_once()
    store.update_item.assert_not_awaited()


def test_query_exception_is_logged_and_swallowed(monkeypatch, caplog):
    store = MagicMock()
    store.query = AsyncMock(side_effect=RuntimeError("dynamo query down"))
    store.update_item = AsyncMock(return_value={"Attributes": {}})
    monkeypatch.setattr(main, "dynamo", store)
    story = {
        "app": "story",
        "id": "COM-100",
        "identifier": "COM-100",
        "state": "Done",
        "started_at": None,
    }

    with caplog.at_level(logging.ERROR):
        result = asyncio.run(main.backfill_terminal_started_at(story))

    assert result is story
    assert story["started_at"] is None
    store.update_item.assert_not_awaited()
    assert any(
        record.levelno == logging.ERROR
        and "failed to query child stories for COM-100" in record.getMessage()
        and "dynamo query down" in record.getMessage()
        for record in caplog.records
    )


def test_non_terminal_state_is_left_unchanged(monkeypatch):
    store = _store(
        [
            {
                "app": "story",
                "id": "CHILD-1",
                "parent": "COM-100",
                "started_at": "2026-12-17T09:00:00+00:00",
            }
        ]
    )
    monkeypatch.setattr(main, "dynamo", store)
    story = {
        "app": "story",
        "id": "COM-100",
        "identifier": "COM-100",
        "state": "In Progress",
        "started_at": None,
    }

    result = asyncio.run(main.backfill_terminal_started_at(story))

    assert result is story
    assert story["started_at"] is None
    store.query.assert_not_awaited()
    store.update_item.assert_not_awaited()


def test_query_result_without_parent_fields_is_treated_as_child_list(monkeypatch):
    store = _store(
        [
            {"id": "CHILD-1", "started_at": "2026-12-16T08:00:00+00:00"},
            {"id": "CHILD-2", "started_at": "2026-12-18T08:00:00+00:00"},
        ]
    )
    monkeypatch.setattr(main, "dynamo", store)
    story = {
        "app": "story",
        "id": "COM-200",
        "state": "Canceled",
        "started_at": None,
    }

    result = asyncio.run(main.backfill_terminal_started_at(story))

    assert result is story
    assert story["started_at"] == "2026-12-16T08:00:00+00:00"
    store.update_item.assert_awaited_once()
    assert store.update_item.await_args.kwargs["key"] == {
        "app": "story",
        "id": "COM-200",
    }


def test_non_dict_story_is_returned_unchanged(monkeypatch):
    store = MagicMock()
    store.query = AsyncMock(return_value=[])
    store.update_item = AsyncMock(return_value={"Attributes": {}})
    monkeypatch.setattr(main, "dynamo", store)

    assert (
        asyncio.run(main.backfill_terminal_started_at("not-a-story")) == "not-a-story"
    )
    store.query.assert_not_awaited()
    store.update_item.assert_not_awaited()


def test_sync_query_result_is_supported(monkeypatch):
    store = MagicMock()
    store.query = MagicMock(
        return_value=[
            {
                "app": "story",
                "id": "CHILD-1",
                "parent": "COM-300",
                "started_at": "2026-12-10T00:00:00+00:00",
            }
        ]
    )
    store.update_item = AsyncMock(return_value={"Attributes": {}})
    monkeypatch.setattr(main, "dynamo", store)
    story = {
        "app": "story",
        "id": "COM-300",
        "state": "Archived",
        "started_at": None,
    }

    result = asyncio.run(main.backfill_terminal_started_at(story))

    assert result is story
    assert story["started_at"] == "2026-12-10T00:00:00+00:00"
    store.query.assert_called_once()
    store.update_item.assert_awaited_once()


def test_update_failure_is_logged_and_swallowed(monkeypatch, caplog):
    store = MagicMock()
    store.query = AsyncMock(
        return_value=[
            {
                "app": "story",
                "id": "CHILD-1",
                "parent": "COM-400",
                "started_at": "2026-12-11T00:00:00+00:00",
            }
        ]
    )
    store.update_item = AsyncMock(side_effect=RuntimeError("dynamo update down"))
    monkeypatch.setattr(main, "dynamo", store)
    story = {
        "app": "story",
        "id": "COM-400",
        "state": "Duplicate",
        "started_at": None,
    }

    with caplog.at_level(logging.ERROR):
        result = asyncio.run(main.backfill_terminal_started_at(story))

    assert result is story
    assert story["started_at"] == "2026-12-11T00:00:00+00:00"
    assert any(
        record.levelno == logging.ERROR
        and "failed to backfill started_at for COM-400" in record.getMessage()
        and "dynamo update down" in record.getMessage()
        for record in caplog.records
    )
