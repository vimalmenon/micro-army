import asyncio
import logging
from unittest.mock import AsyncMock, patch

import apply


def _orphan(story_id="S-1", criteria="Done", parent=None):
    return {
        "app": "story",
        "id": story_id,
        "identifier": story_id,
        "title": "Orphan story",
        "acceptance_criteria": criteria,
        "parent": parent,
        "created_at": "2026-01-01T00:00:00+00:00",
    }


def _existing_wrapper():
    return {
        "app": "story",
        "id": apply.WRAPPER_ID,
        "identifier": apply.WRAPPER_ID,
        "title": "Main story wrapper",
        "main_story": True,
    }


def test_existing_main_story_wrapper_is_queried_and_skipped(caplog):
    orphan = _orphan()
    existing_wrapper = _existing_wrapper()
    get_item = AsyncMock(return_value=existing_wrapper)
    put_item = AsyncMock(return_value={"ok": True})

    with (
        patch.object(apply, "get_item", new=get_item),
        patch.object(apply, "put_item", new=put_item),
        caplog.at_level(logging.DEBUG, logger="apply"),
    ):
        writes = asyncio.run(apply.apply_story_structure([orphan]))

    # Existing wrapper is detected and NOT rewritten; the orphan is linked to it.
    assert writes == put_item.await_count == 1
    get_item.assert_awaited_once_with("story", apply.WRAPPER_ID)
    written = [call.args[0] for call in put_item.await_args_list]
    assert not any(item.get("main_story") for item in written)
    linked = written[0]
    assert linked["app"] == "story"
    assert linked["id"] == "S-1"
    assert linked["parent"] == apply.WRAPPER_ID
    assert any("already exists; skipping" in message for message in caplog.messages)


def test_repeated_apply_with_existing_wrapper_links_once_and_is_idempotent():
    store = {
        "S-1": _orphan(),
        apply.WRAPPER_ID: _existing_wrapper(),
    }

    async def query_items(app="story"):
        return [dict(item) for item in store.values()]

    async def get_item(app, id_):
        item = store.get(id_)
        return dict(item) if isinstance(item, dict) else None

    async def put_item(item):
        store[item["id"]] = dict(item)
        return item

    query = AsyncMock(side_effect=query_items)
    get = AsyncMock(side_effect=get_item)
    put = AsyncMock(side_effect=put_item)

    with (
        patch.object(apply, "query_items", new=query),
        patch.object(apply, "get_item", new=get),
        patch.object(apply, "put_item", new=put),
    ):
        first_writes = asyncio.run(apply.apply_story_structure())
        first_put_calls = put.await_count
        second_writes = asyncio.run(apply.apply_story_structure())
        second_put_calls = put.await_count - first_put_calls

    assert first_writes == first_put_calls == 1
    assert second_writes == second_put_calls == 0
    assert store["S-1"]["parent"] == apply.WRAPPER_ID
    wrappers = [key for key, item in store.items() if item.get("main_story")]
    assert wrappers == [apply.WRAPPER_ID]


def test_missing_wrapper_is_created_and_orphan_linked_with_actual_write_count():
    orphan = _orphan()
    get_item = AsyncMock(return_value=None)
    put_item = AsyncMock(return_value={"ok": True})

    with (
        patch.object(apply, "get_item", new=get_item),
        patch.object(apply, "put_item", new=put_item),
    ):
        writes = asyncio.run(apply.apply_story_structure([orphan]))

    assert writes == put_item.await_count == 2
    get_item.assert_awaited_once_with("story", apply.WRAPPER_ID)
    written = [call.args[0] for call in put_item.await_args_list]
    wrapper = next(item for item in written if item.get("main_story"))
    assert wrapper["app"] == "story"
    assert wrapper["id"] == apply.WRAPPER_ID
    assert wrapper["acceptance_criteria"] == apply.PLACEHOLDER
    assert wrapper["created_at"].endswith("+00:00")
    assert wrapper["updated_at"].endswith("+00:00")
    linked = next(item for item in written if not item.get("main_story"))
    assert linked["id"] == "S-1"
    assert linked["parent"] == apply.WRAPPER_ID


def test_write_counter_counts_only_actual_writes_when_wrapper_exists():
    orphan = _orphan(criteria="")
    get_item = AsyncMock(
        side_effect=[
            None,
            _existing_wrapper(),
        ]
    )
    put_item = AsyncMock(return_value={"ok": True})

    with (
        patch.object(apply, "get_item", new=get_item),
        patch.object(apply, "put_item", new=put_item),
    ):
        writes = asyncio.run(apply.apply_story_structure([orphan]))

    # One placeholder write for S-1 + one orphan link write; no wrapper write.
    assert writes == put_item.await_count == 2
    get_item.assert_any_await("story", "S-1")
    get_item.assert_any_await("story", apply.WRAPPER_ID)
    written = [call.args[0] for call in put_item.await_args_list]
    assert not any(item.get("main_story") for item in written)
    placeholder = next(
        item for item in written if item.get("id") == "S-1" and item["parent"] is None
    )
    assert placeholder["acceptance_criteria"] == apply.PLACEHOLDER
    linked = next(item for item in written if item.get("parent") == apply.WRAPPER_ID)
    assert linked["id"] == "S-1"
    assert linked["acceptance_criteria"] == apply.PLACEHOLDER
