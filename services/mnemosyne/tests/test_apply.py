import asyncio
import json
from unittest.mock import AsyncMock, patch

import apply


def _initial_store():
    return {
        "S-1": {
            "app": "story",
            "id": "S-1",
            "identifier": "S-1",
            "title": "Missing criteria",
            "acceptance_criteria": "",
            "parent": "MAIN-1",
            "created_at": "2026-01-01T00:00:00+00:00",
        },
        "S-2": {
            "app": "story",
            "id": "S-2",
            "identifier": "S-2",
            "title": "Orphan",
            "acceptance_criteria": "Done",
            "parent": None,
            "created_at": "2026-01-01T00:00:00+00:00",
        },
    }


def test_second_apply_run_performs_zero_put_item_calls():
    store = _initial_store()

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
        snapshot = {key: dict(value) for key, value in store.items()}

        second_writes = asyncio.run(apply.apply_story_structure())
        second_put_calls = put.await_count - first_put_calls

    assert first_writes == first_put_calls == 3
    assert first_put_calls > 0
    assert second_put_calls == 0
    assert second_writes == 0
    assert store == snapshot


def _initial_store_needing_placeholders_and_wrapper():
    return {
        "S-1": {
            "app": "story",
            "id": "S-1",
            "identifier": "S-1",
            "title": "Missing criteria",
            "acceptance_criteria": "",
            "parent": "MAIN-1",
            "created_at": "2026-01-01T00:00:00+00:00",
        },
        "S-2": {
            "app": "story",
            "id": "S-2",
            "identifier": "S-2",
            "title": "Orphan without criteria",
            "acceptance_criteria": "",
            "parent": None,
            "created_at": "2026-01-01T00:00:00+00:00",
        },
        "S-3": {
            "app": "story",
            "id": "S-3",
            "identifier": "S-3",
            "title": "Has criteria",
            "acceptance_criteria": "## Acceptance Criteria\n- Works",
            "parent": "MAIN-1",
            "created_at": "2026-01-01T00:00:00+00:00",
        },
    }


def _canonical_bytes(store):
    return json.dumps(store, sort_keys=True).encode("utf-8")


def test_repeated_apply_runs_produce_byte_identical_record_state():
    store = _initial_store_needing_placeholders_and_wrapper()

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
        state_after_first_run = _canonical_bytes(store)
        first_put_calls = put.await_count

        second_writes = asyncio.run(apply.apply_story_structure())
        state_after_second_run = _canonical_bytes(store)
        second_put_calls = put.await_count - first_put_calls

    # First run wrote placeholders for S-1 and S-2, created the wrapper and linked S-2.
    assert first_writes == first_put_calls == 4
    assert store["S-1"]["acceptance_criteria"] == apply.PLACEHOLDER
    assert store["S-2"]["acceptance_criteria"] == apply.PLACEHOLDER
    assert store["S-2"]["parent"] == apply.WRAPPER_ID
    assert store[apply.WRAPPER_ID]["main_story"] is True
    assert store[apply.WRAPPER_ID]["acceptance_criteria"] == apply.PLACEHOLDER
    assert store["S-3"]["acceptance_criteria"] == "## Acceptance Criteria\n- Works"

    # Second run is a no-op and leaves the serialized record state byte-identical.
    assert second_writes == 0
    assert second_put_calls == 0
    assert state_after_second_run == state_after_first_run


def test_second_apply_run_cli_prints_zero_writes_summary(capsys):
    store = _initial_store()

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
        assert apply.main(["--apply"]) == 0
        first_out = capsys.readouterr().out
        assert "Apply summary: 3 writes" in first_out
        first_put_calls = put.await_count

        assert apply.main(["--apply"]) == 0
        second_out = capsys.readouterr().out
        second_put_calls = put.await_count - first_put_calls

    assert second_put_calls == 0
    assert "Apply summary: 0 writes" in second_out
    assert first_out != second_out
