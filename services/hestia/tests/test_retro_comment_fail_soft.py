import asyncio
import logging
from datetime import date
from unittest.mock import AsyncMock, patch

import retro


def _client():
    client = AsyncMock()
    client.get_backlog = AsyncMock(return_value=[])
    client.create_issue = AsyncMock(return_value={"identifier": "COM-901"})
    client.add_label = AsyncMock(return_value={"identifier": "COM-901"})
    client.add_comment = AsyncMock(return_value={"id": "c1"})
    client.update_issue = AsyncMock(return_value={"identifier": "COM-901"})
    client.update_state = AsyncMock(
        return_value={"identifier": "COM-901", "state": "Archived"}
    )
    return client


def test_create_appends_comment_to_created_story():
    client = _client()

    async def scenario():
        with patch.object(retro, "mnemosyne_client", new=client):
            return await retro.publish_daily_retro(date(2026, 12, 18), "desc")

    result = asyncio.run(scenario())

    assert result == {"action": "created", "identifier": "COM-901"}
    client.create_issue.assert_awaited_once_with(
        "Retro — 2026-12-18", description="desc", labels=["profile:admin"]
    )
    client.add_label.assert_awaited_once_with("COM-901", retro.RETRO_LABEL)
    client.add_comment.assert_awaited_once_with(
        "COM-901", "Retro generated for 2026-12-18"
    )
    client.update_state.assert_awaited_once_with("COM-901", "Archived")


def test_comment_failure_on_create_is_logged_and_story_persisted(caplog):
    client = _client()
    client.add_comment = AsyncMock(side_effect=RuntimeError("comment down"))

    async def scenario():
        with patch.object(retro, "mnemosyne_client", new=client):
            return await retro.publish_daily_retro(date(2026, 12, 18), "desc")

    with caplog.at_level(logging.ERROR, logger="retro"):
        result = asyncio.run(scenario())

    assert result == {"action": "created", "identifier": "COM-901"}
    client.create_issue.assert_awaited_once()
    client.add_label.assert_awaited_once()
    client.add_comment.assert_awaited_once()
    client.update_state.assert_awaited_once_with("COM-901", "Archived")
    assert any(
        "retro story comment failed for COM-901: comment down" in record.getMessage()
        for record in caplog.records
    )


def test_comment_failure_on_update_is_logged_and_update_persisted(caplog):
    client = _client()
    client.get_backlog = AsyncMock(
        return_value=[
            {
                "identifier": "COM-901",
                "title": "Retro — 2026-12-18",
                "description": "old",
                "labels": [retro.RETRO_LABEL],
            }
        ]
    )
    client.add_comment = AsyncMock(side_effect=RuntimeError("comment down"))

    async def scenario():
        with patch.object(retro, "mnemosyne_client", new=client):
            return await retro.publish_daily_retro(date(2026, 12, 18), "new desc")

    with caplog.at_level(logging.ERROR, logger="retro"):
        result = asyncio.run(scenario())

    assert result == {"action": "updated", "identifier": "COM-901"}
    client.update_issue.assert_awaited_once_with("COM-901", description="new desc")
    client.add_comment.assert_awaited_once()
    client.get_backlog.assert_awaited_once_with()
    client.update_state.assert_awaited_once_with("COM-901", "Archived")
    assert any(
        "retro story comment failed for COM-901: comment down" in record.getMessage()
        for record in caplog.records
    )
