import asyncio
from datetime import date
from unittest.mock import AsyncMock, patch

import retro


def test_daily_retro_flow_rerun_updates_and_comments_without_duplicate_story():
    day = date(2026, 12, 18)
    title = "Retro — 2026-12-18"
    existing_id = "COM-900"
    client = AsyncMock()
    client.get_backlog = AsyncMock(return_value=[])
    client.create_issue = AsyncMock(return_value={"identifier": existing_id})
    client.add_label = AsyncMock(return_value={"identifier": existing_id})
    client.add_comment = AsyncMock(return_value={"id": "comment"})
    client.update_issue = AsyncMock(return_value={"identifier": existing_id})

    async def scenario():
        with patch.object(retro, "mnemosyne_client", new=client):
            first = await retro.publish_daily_retro(day, "first description")
            client.get_backlog.return_value = [
                {
                    "identifier": existing_id,
                    "title": title,
                    "description": "old",
                    "labels": [retro.RETRO_LABEL],
                }
            ]
            second = await retro.publish_daily_retro(day, "second description")
        return first, second

    first, second = asyncio.run(scenario())

    assert first == {"action": "created", "identifier": existing_id}
    assert second == {"action": "updated", "identifier": existing_id}
    assert client.create_issue.await_count == 1
    client.update_issue.assert_awaited_once_with(
        existing_id, description="second description"
    )
    assert client.add_comment.await_count == 2
    identifier, body = client.add_comment.await_args.args
    assert identifier == existing_id
    assert "Retro update for 2026-12-18" in body
    client.add_label.assert_awaited_once_with(existing_id, retro.RETRO_LABEL)
    assert client.get_backlog.await_count == 2
