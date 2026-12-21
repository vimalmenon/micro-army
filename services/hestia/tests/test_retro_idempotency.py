import asyncio
from datetime import date
from unittest.mock import AsyncMock, call, patch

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
    client.update_state = AsyncMock(
        return_value={"identifier": existing_id, "state": "Archived"}
    )

    async def scenario():
        with patch.object(retro, "mnemosyne_client", new=client):
            first = await retro.publish_daily_retro(day, "first description")
            client.get_backlog.return_value = [
                {
                    "identifier": existing_id,
                    "title": title,
                    "description": "old",
                    "state": "Archived",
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
    assert client.get_backlog.await_args_list == [
        call(),
        call(state="Archived", label=retro.RETRO_LABEL),
        call(),
    ]
    assert client.update_state.await_args_list == [
        call(existing_id, "Archived"),
        call(existing_id, "Archived"),
    ]


def test_publish_daily_retro_archives_the_created_record():
    day = date(2026, 12, 18)
    client = AsyncMock()
    client.get_backlog = AsyncMock(return_value=[])
    client.create_issue = AsyncMock(return_value={"identifier": "COM-910"})
    client.add_label = AsyncMock(return_value={"identifier": "COM-910"})
    client.add_comment = AsyncMock(return_value={"id": "comment"})
    client.update_state = AsyncMock(
        return_value={"identifier": "COM-910", "state": "Archived"}
    )

    async def scenario():
        with patch.object(retro, "mnemosyne_client", new=client):
            return await retro.publish_daily_retro(day, "description")

    result = asyncio.run(scenario())

    assert result == {"action": "created", "identifier": "COM-910"}
    client.update_state.assert_awaited_once_with("COM-910", "Archived")


def test_publish_daily_retro_finds_archived_record_when_backlog_omits_it():
    day = date(2026, 12, 18)
    archived_id = "COM-920"
    client = AsyncMock()
    client.get_backlog = AsyncMock(
        side_effect=lambda *, state=None, label=None, **_: (
            [
                {
                    "identifier": archived_id,
                    "title": "Retro — 2026-12-18",
                    "description": "old",
                    "state": "Archived",
                    "labels": [retro.RETRO_LABEL],
                }
            ]
            if state == "Archived" and label == retro.RETRO_LABEL
            else []
        )
    )
    client.create_issue = AsyncMock(return_value={"identifier": "COM-NEW"})
    client.add_label = AsyncMock()
    client.add_comment = AsyncMock(return_value={"id": "comment"})
    client.update_issue = AsyncMock(return_value={"identifier": archived_id})
    client.update_state = AsyncMock(
        return_value={"identifier": archived_id, "state": "Archived"}
    )

    async def scenario():
        with patch.object(retro, "mnemosyne_client", new=client):
            return await retro.publish_daily_retro(day, "new description")

    result = asyncio.run(scenario())

    assert result == {"action": "updated", "identifier": archived_id}
    client.create_issue.assert_not_awaited()
    client.update_issue.assert_awaited_once_with(
        archived_id, description="new description"
    )
    client.add_comment.assert_awaited_once_with(
        archived_id, "Retro update for 2026-12-18"
    )
    client.update_state.assert_awaited_once_with(archived_id, "Archived")
    assert client.get_backlog.await_args_list == [
        call(),
        call(state="Archived", label=retro.RETRO_LABEL),
    ]
