import asyncio
import logging
from datetime import date
from unittest.mock import AsyncMock, patch

import main
import retro


def _mock_client():
    client = AsyncMock()
    client.get_backlog = AsyncMock(return_value=[])
    client.create_issue = AsyncMock(return_value={"identifier": "COM-999"})
    client.add_label = AsyncMock(return_value={"identifier": "COM-999"})
    client.add_comment = AsyncMock(return_value={"id": "c1"})
    client.update_issue = AsyncMock(return_value={"identifier": "COM-999"})
    return client


def test_create_daily_retro_story_asserts_title_label_description_comment_and_info_log(
    caplog,
):
    day = date.today()
    report = {
        "day": day.isoformat(),
        "groomed": 4,
        "completed": 3,
        "qa_pass": 2,
        "qa_fail": 1,
        "went_well": ["COM-1: Grooming clarified acceptance criteria"],
        "went_wrong": ["COM-2: QA failed first pass"],
    }
    client = _mock_client()

    async def scenario():
        with patch.object(retro, "mnemosyne_client", new=client):
            return await main.create_daily_retro_story(day=day, report=report)

    with caplog.at_level(logging.INFO, logger="retro"):
        result = asyncio.run(scenario())

    assert result["action"] == "created"
    assert result["identifier"] == "COM-999"
    assert result["description"] == main.build_retro_story_description(report)

    client.create_issue.assert_awaited_once()
    args, kwargs = client.create_issue.await_args
    title = args[0]
    description = kwargs["description"]
    assert title == f"Retro — {day.isoformat()}"
    assert title == f"Retro — {date.today().isoformat()}"
    assert "## Metrics" in description
    assert "- Groomed: 4" in description
    assert "- Completed: 3" in description
    assert "## What went well" in description
    assert "COM-1: Grooming clarified acceptance criteria" in description
    assert "## What went wrong" in description
    assert "COM-2: QA failed first pass" in description

    client.add_label.assert_awaited_once_with("COM-999", "retro:daily")
    assert retro.RETRO_LABEL == "retro:daily"

    client.add_comment.assert_awaited_once()
    comment_args, _ = client.add_comment.await_args
    assert comment_args[0] == "COM-999"
    assert comment_args[1] == f"Retro generated for {day.isoformat()}"
    assert any(
        record.levelno == logging.INFO
        and "retro story created for" in record.getMessage()
        for record in caplog.records
    )
