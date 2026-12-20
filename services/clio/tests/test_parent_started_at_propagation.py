import asyncio
import inspect
import logging
from unittest.mock import AsyncMock, MagicMock

import pytest

import main

STARTED_AT = "2026-12-20T12:00:00Z"


def test_helper_is_module_level_typed_and_documented():
    helper = main.propagate_parent_started_at

    assert callable(helper)
    assert helper.__module__ == main.__name__
    assert helper.__qualname__ == "propagate_parent_started_at"
    assert helper.__doc__ and helper.__doc__.strip()
    signature = inspect.signature(helper)
    assert signature.return_annotation is not inspect.Signature.empty
    for name in ("story", "parent"):
        assert signature.parameters[name].annotation is not inspect.Parameter.empty


@pytest.mark.parametrize("parent_fields", [{}, {"started_at": None}])
def test_propagates_to_parent_without_started_at(monkeypatch, caplog, parent_fields):
    parent = {"id": "P-1", **parent_fields}
    story = {"id": "S-1", "started_at": STARTED_AT, "parent_id": "P-1"}
    update = AsyncMock()
    get = MagicMock()
    monkeypatch.setattr(main.dynamo, "update_item", update)
    monkeypatch.setattr(main.dynamo, "get_item", get)

    with caplog.at_level(logging.INFO, logger=main.__name__):
        assert asyncio.run(main.propagate_parent_started_at(story, parent)) is True

    assert parent["started_at"] == STARTED_AT
    get.assert_not_called()
    update.assert_awaited_once_with(
        main.settings.dynamo_table_name,
        key={"app": "story", "id": "P-1"},
        update_expression="SET started_at = :started_at",
        expression_attr_values={":started_at": STARTED_AT},
    )
    assert (
        main.__name__,
        logging.INFO,
        "Propagated started_at for parent P-1 from story S-1",
    ) in caplog.record_tuples


@pytest.mark.parametrize("parent_started_at", ["2026-12-19T12:00:00Z", ""])
def test_preserves_non_null_parent_started_at(monkeypatch, parent_started_at):
    parent = {"id": "P-1", "started_at": parent_started_at}
    story = {"id": "S-1", "started_at": STARTED_AT}
    update = AsyncMock()
    monkeypatch.setattr(main.dynamo, "update_item", update)

    assert asyncio.run(main.propagate_parent_started_at(story, parent)) is False

    assert parent["started_at"] == parent_started_at
    update.assert_not_called()


@pytest.mark.parametrize(
    "story_fields",
    [{}, {"started_at": None}, {"started_at": " \t"}, {"started_at": 123}],
)
def test_skips_invalid_child_started_at(monkeypatch, caplog, story_fields):
    story = {"id": "S-1", **story_fields}
    parent = {"id": "P-1", "started_at": None}
    update = AsyncMock()
    monkeypatch.setattr(main.dynamo, "update_item", update)

    assert asyncio.run(main.propagate_parent_started_at(story, parent)) is False

    assert parent["started_at"] is None
    update.assert_not_called()
    assert not caplog.records


def test_write_failure_leaves_parent_unchanged(monkeypatch, caplog):
    story = {"id": "S-1", "started_at": STARTED_AT}
    parent = {"id": "P-1", "started_at": None}
    update = AsyncMock(side_effect=RuntimeError("write failed"))
    monkeypatch.setattr(main.dynamo, "update_item", update)

    assert asyncio.run(main.propagate_parent_started_at(story, parent)) is False

    assert parent["started_at"] is None
    update.assert_awaited_once()
    assert (
        main.__name__,
        logging.ERROR,
        "Failed to propagate parent started_at for story S-1 (parent P-1): write failed",
    ) in caplog.record_tuples


@pytest.mark.parametrize("get_mock", [MagicMock, AsyncMock])
def test_looks_up_omitted_parent(monkeypatch, get_mock):
    story = {"id": "S-1", "started_at": STARTED_AT, "parent_id": " P-1 "}
    parent = {"id": "P-1"}
    get = get_mock(return_value=parent)
    update = MagicMock()
    monkeypatch.setattr(main.dynamo, "get_item", get)
    monkeypatch.setattr(main.dynamo, "update_item", update)

    assert asyncio.run(main.propagate_parent_started_at(story)) is True

    get.assert_called_once_with(
        main.settings.dynamo_table_name, {"app": "story", "id": "P-1"}
    )
    update.assert_called_once_with(
        main.settings.dynamo_table_name,
        key={"app": "story", "id": "P-1"},
        update_expression="SET started_at = :started_at",
        expression_attr_values={":started_at": STARTED_AT},
    )
    assert parent["started_at"] == STARTED_AT


def test_lookup_failure_skips_write(monkeypatch, caplog):
    story = {"id": "S-1", "started_at": STARTED_AT, "parent_id": "P-1"}
    get = MagicMock(side_effect=RuntimeError("lookup failed"))
    update = AsyncMock()
    monkeypatch.setattr(main.dynamo, "get_item", get)
    monkeypatch.setattr(main.dynamo, "update_item", update)

    assert asyncio.run(main.propagate_parent_started_at(story)) is False

    update.assert_not_called()
    assert (
        main.__name__,
        logging.ERROR,
        "Failed to propagate parent started_at for story S-1 (parent P-1): lookup failed",
    ) in caplog.record_tuples


def test_skips_parent_without_id(monkeypatch):
    story = {"id": "S-1", "started_at": STARTED_AT}
    parent = {"started_at": None}
    update = AsyncMock()
    monkeypatch.setattr(main.dynamo, "update_item", update)

    assert asyncio.run(main.propagate_parent_started_at(story, parent)) is False

    assert parent["started_at"] is None
    update.assert_not_called()
