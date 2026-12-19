import asyncio
import logging
from unittest.mock import AsyncMock, patch

import apply


def _orphan(story_id="S-1"):
    return {
        "app": "story",
        "id": story_id,
        "identifier": story_id,
        "title": "Orphan story",
        "acceptance_criteria": "Done",
        "parent": None,
        "created_at": "2026-01-01T00:00:00+00:00",
    }


def test_wrapper_creation_logs_info_with_app_and_id(caplog):
    get_item = AsyncMock(return_value=None)
    put_item = AsyncMock(return_value={"ok": True})
    with (
        patch.object(apply, "get_item", new=get_item),
        patch.object(apply, "put_item", new=put_item),
        caplog.at_level(logging.INFO, logger="apply"),
    ):
        asyncio.run(apply.apply_story_structure([_orphan()]))

    created = [
        r
        for r in caplog.records
        if r.levelno == logging.INFO and "created main-story wrapper" in r.getMessage()
    ]
    assert len(created) == 1
    message = created[0].getMessage()
    assert "app=story" in message
    assert f"id={apply.WRAPPER_ID}" in message


def test_wrapper_skip_path_does_not_log_info(caplog):
    existing = {"app": "story", "id": apply.WRAPPER_ID, "main_story": True}
    get_item = AsyncMock(return_value=existing)
    put_item = AsyncMock()
    with (
        patch.object(apply, "get_item", new=get_item),
        patch.object(apply, "put_item", new=put_item),
        caplog.at_level(logging.INFO, logger="apply"),
    ):
        asyncio.run(apply.apply_story_structure([_orphan()]))

    # Existing wrapper is not recreated and no creation/skip info is logged;
    # the only write is the orphan link (reusing the existing wrapper).
    created_or_skipped = [
        r
        for r in caplog.records
        if r.levelno == logging.INFO
        and (
            "created main-story wrapper" in r.getMessage().lower()
            or "already exists; skipping" in r.getMessage().lower()
        )
    ]
    assert not created_or_skipped
    put_item.assert_awaited_once()
    linked = put_item.await_args.args[0]
    assert linked["id"] == "S-1"
    assert linked["parent"] == apply.WRAPPER_ID
    assert not linked.get("main_story")
