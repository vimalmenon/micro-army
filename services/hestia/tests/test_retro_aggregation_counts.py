import asyncio
from unittest.mock import AsyncMock, patch

import main

DAY = "2026-12-18"
PREVIOUS_DAY = "2026-12-17"


def test_retro_aggregation_output_asserts_groomed_and_completed_counts():
    issues = [
        {
            "identifier": "COM-1",
            "grooming_completed_at": f"{DAY}T08:00:00Z",
            "completed_at": f"{PREVIOUS_DAY}T23:00:00Z",
        },
        {
            "identifier": "COM-2",
            "grooming_completed_at": f"{PREVIOUS_DAY}T08:00:00Z",
            "completed_at": f"{DAY}T12:00:00Z",
        },
        {
            "identifier": "COM-3",
            "grooming_completed_at": f"{DAY}T09:00:00Z",
            "completed_at": f"{DAY}T13:00:00Z",
        },
    ]
    with (
        patch.object(
            main.mnemosyne_client, "get_issues", AsyncMock(return_value=issues)
        ),
        patch.object(
            main.mnemosyne_client, "get_issue_history", AsyncMock(return_value=[])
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

    assert report["metrics"]["groomed"] == 2
    assert report["metrics"]["completed"] == 2
    assert report["day"] == DAY
