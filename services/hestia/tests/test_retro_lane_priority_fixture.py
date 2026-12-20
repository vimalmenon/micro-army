"""Fixture assertions for retro lane throughput and priority mix."""

import asyncio
from unittest.mock import AsyncMock, patch

import main

DAY = "2026-12-18"
PREVIOUS_DAY = "2026-12-17"

ISSUES = [
    {
        "identifier": "COM-1",
        "completed_at": f"{DAY}T10:00:00Z",
        "labels": ["agent:mac3"],
        "priority": 2,
    },
    {
        "identifier": "COM-2",
        "completed_at": f"{DAY}T11:00:00Z",
        "labels": ["agent:mac2"],
        "priority": "P2",
    },
    {
        "identifier": "COM-3",
        "completed_at": f"{DAY}T12:00:00Z",
        "labels": [],
        "priority": 1,
    },
    {
        "identifier": "COM-4",
        "completed_at": f"{DAY}T13:00:00Z",
        "labels": ["agent:mac2"],
        "priority": 4,
    },
    {
        "identifier": "COM-5",
        "completed_at": f"{PREVIOUS_DAY}T12:00:00Z",
        "labels": ["agent:mac3"],
        "priority": 0,
    },
]


def test_build_retro_report_lane_throughput_and_priority_mix_match_fixture():
    with (
        patch.object(
            main.mnemosyne_client, "get_issues", AsyncMock(return_value=ISSUES)
        ),
        patch.object(
            main.mnemosyne_client,
            "get_issue_history",
            AsyncMock(return_value=[]),
        ),
        patch.object(
            main.mnemosyne_client,
            "get_issue_comments",
            AsyncMock(return_value=[]),
        ),
        patch.object(
            main.mnemosyne_client,
            "get_issue_timestamps",
            AsyncMock(return_value=[]),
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

    assert report["lane_throughput"] == {"homelab": 1, "mac2": 2, "mac3": 1}
    assert report["metrics"]["lane_throughput"] == {"homelab": 1, "mac2": 2, "mac3": 1}
    assert report["priority_mix"] == {"P0": 1, "P1": 1, "P2": 2, "P4": 1}
    assert report["metrics"]["priority_mix"] == {"P0": 1, "P1": 1, "P2": 2, "P4": 1}
    assert report["day"] == DAY
