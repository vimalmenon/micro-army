import asyncio
from unittest.mock import AsyncMock, patch

import main

DAY = "2026-12-18"
PREVIOUS_DAY = "2026-12-17"


def _history_event(issue_id, old, new, at):
    return {
        "issue_id": issue_id,
        "field": "state",
        "old_value": old,
        "new_value": new,
        "at": at,
    }


def test_retro_aggregation_asserts_rework_count_from_mocked_events():
    history = [
        _history_event("COM-1", "In Review", "In Progress", f"{DAY}T10:00:00Z"),
        _history_event("COM-1", "In Review", "In Progress", f"{DAY}T11:00:00Z"),
        _history_event("COM-2", "Done", "In Progress", f"{DAY}T12:00:00Z"),
        _history_event(
            "COM-3", "In Review", "In Progress", f"{PREVIOUS_DAY}T12:00:00Z"
        ),
        _history_event("COM-4", "In Progress", "In Review", f"{DAY}T13:00:00Z"),
    ]
    with (
        patch.object(main.mnemosyne_client, "get_issues", AsyncMock(return_value=[])),
        patch.object(
            main.mnemosyne_client, "get_issue_history", AsyncMock(return_value=history)
        ),
        patch.object(
            main.mnemosyne_client, "get_issue_comments", AsyncMock(return_value=[])
        ),
        patch.object(
            main.mnemosyne_client, "get_issue_timestamps", AsyncMock(return_value=[])
        ),
        patch.object(
            main.mnemosyne_client, "get_qa_verdict", AsyncMock(return_value=[])
        ),
        patch.object(
            main.mnemosyne_client, "get_qa_reviewer", AsyncMock(return_value=[])
        ),
        patch.object(
            main.mnemosyne_client, "get_qa_evidence", AsyncMock(return_value=[])
        ),
        patch.object(main.mnemosyne_client, "get_labels", AsyncMock(return_value=[])),
        patch.object(
            main.mnemosyne_client, "get_priority", AsyncMock(return_value=None)
        ),
    ):
        report = asyncio.run(main.build_retro_report(DAY))

    assert report["metrics"]["rework"] == 2
    assert report["day"] == DAY
