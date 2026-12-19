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

    assert not [
        r
        for r in caplog.records
        if r.levelno == logging.INFO
        and ("wrapper" in r.getMessage().lower() or "created" in r.getMessage().lower())
    ]
    put_item.assert_not_awaited()
