import asyncio
from unittest.mock import AsyncMock, patch

import apply


def _orphan(story_id="S-1", criteria="Done"):
    return {
        "app": "story",
        "id": story_id,
        "identifier": story_id,
        "title": "Orphan story",
        "acceptance_criteria": criteria,
        "parent": None,
        "created_at": "2026-01-01T00:00:00+00:00",
    }


def test_existing_main_story_wrapper_is_queried_and_skipped():
    orphan = _orphan()
    get_item = AsyncMock(
        return_value={"app": "story", "id": apply.WRAPPER_ID, "main_story": True}
    )
    put_item = AsyncMock()

    with (
        patch.object(apply, "get_item", new=get_item),
        patch.object(apply, "put_item", new=put_item),
    ):
        writes = asyncio.run(apply.apply_story_structure([orphan]))

    assert writes == 0
    get_item.assert_awaited_once_with("story", apply.WRAPPER_ID)
    put_item.assert_not_awaited()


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
            {"app": "story", "id": apply.WRAPPER_ID, "main_story": True},
        ]
    )
    put_item = AsyncMock(return_value={"ok": True})

    with (
        patch.object(apply, "get_item", new=get_item),
        patch.object(apply, "put_item", new=put_item),
    ):
        writes = asyncio.run(apply.apply_story_structure([orphan]))

    assert writes == put_item.await_count == 1
    get_item.assert_any_await("story", "S-1")
    get_item.assert_any_await("story", apply.WRAPPER_ID)
    written = put_item.await_args.args[0]
    assert written["id"] == "S-1"
    assert written["acceptance_criteria"] == apply.PLACEHOLDER
