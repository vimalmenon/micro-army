import asyncio
import logging
from unittest.mock import AsyncMock, patch

import apply


def _stories(parent="TOP", criteria=""):
    return [
        {"id": story_id, "parent": parent, "acceptance_criteria": criteria}
        for story_id in ("S-1", "S-2")
    ]


def test_put_item_failure_logs_error_and_continues_remaining_stories(caplog):
    get_item = AsyncMock(return_value=None)
    put_item = AsyncMock(side_effect=[RuntimeError("clio write failed"), {"ok": True}])

    with (
        patch.object(apply, "get_item", new=get_item),
        patch.object(apply, "put_item", new=put_item),
        caplog.at_level(logging.ERROR, logger=apply.__name__),
    ):
        writes = asyncio.run(apply.apply_story_structure(_stories()))

    assert writes == 1
    assert put_item.await_count == 2
    written = [call.args[0] for call in put_item.await_args_list]
    assert [item["id"] for item in written] == ["S-1", "S-2"]
    assert written[1]["acceptance_criteria"] == apply.PLACEHOLDER
    assert caplog.messages == [
        "failed to write acceptance criteria placeholder for S-1: clio write failed"
    ]


def test_all_put_item_failures_return_zero_writes_without_raising(caplog):
    get_item = AsyncMock(return_value=None)
    put_item = AsyncMock(side_effect=RuntimeError("down"))

    with (
        patch.object(apply, "get_item", new=get_item),
        patch.object(apply, "put_item", new=put_item),
        caplog.at_level(logging.ERROR, logger=apply.__name__),
    ):
        writes = asyncio.run(apply.apply_story_structure(_stories()))

    assert writes == 0
    assert put_item.await_count == 2
    assert [record.levelno for record in caplog.records] == [logging.ERROR, logging.ERROR]


def test_wrapper_put_failure_is_fail_soft_and_skips_orphan_linking(caplog):
    get_item = AsyncMock(return_value=None)
    put_item = AsyncMock(side_effect=RuntimeError("wrapper write failed"))

    with (
        patch.object(apply, "get_item", new=get_item),
        patch.object(apply, "put_item", new=put_item),
        caplog.at_level(logging.ERROR, logger=apply.__name__),
    ):
        writes = asyncio.run(
            apply.apply_story_structure(_stories(parent=None, criteria="Done")[:1])
        )

    assert writes == 0
    assert put_item.await_count == 1
    assert put_item.await_args.args[0]["id"] == apply.WRAPPER_ID
    assert (
        "failed to create main-story wrapper main-story:backfill: wrapper write failed"
        in caplog.text
    )


def test_orphan_link_put_failure_continues_to_next_orphan(caplog):
    get_item = AsyncMock(side_effect=[None])
    put_item = AsyncMock(
        side_effect=[{"ok": True}, RuntimeError("link failed"), {"ok": True}]
    )

    with (
        patch.object(apply, "get_item", new=get_item),
        patch.object(apply, "put_item", new=put_item),
        caplog.at_level(logging.ERROR, logger=apply.__name__),
    ):
        writes = asyncio.run(
            apply.apply_story_structure(_stories(parent=None, criteria="Done"))
        )

    assert writes == 2
    assert put_item.await_count == 3
    assert (
        "failed to link orphan S-1 to wrapper main-story:backfill: link failed"
        in caplog.text
    )
    written = put_item.await_args.args[0]
    assert written["id"] == "S-2"
    assert written["parent"] == apply.WRAPPER_ID
