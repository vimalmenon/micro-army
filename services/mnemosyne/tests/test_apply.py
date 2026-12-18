import asyncio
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
