import asyncio
from unittest.mock import AsyncMock, patch

import main
import retro

DAY = "2026-12-18"
PREVIOUS_DAY = "2026-12-17"


def test_retro_aggregation_output_asserts_lane_throughput_per_lane():
    issues = [
        # No issue label: lane comes from a mocked label transition (agent:macbook).
        {"identifier": "COM-1", "completed_at": f"{DAY}T10:00:00Z"},
        {
            "identifier": "COM-2",
            "completed_at": f"{DAY}T11:00:00Z",
            "labels": ["agent:mac2"],
        },
        {
            "identifier": "COM-3",
            "completed_at": f"{DAY}T12:00:00Z",
            "labels": ["agent:mac3"],
        },
        # Completed on the previous day: must not count toward the day's lanes.
        {
            "identifier": "COM-4",
            "completed_at": f"{PREVIOUS_DAY}T12:00:00Z",
            "labels": ["agent:macbook"],
        },
        # Unlabelled completed story falls back to the homelab lane.
        {"identifier": "COM-5", "completed_at": f"{DAY}T13:00:00Z"},
        # Lane assigned only by a mocked lane transition event (new_value agent:mac2).
        {"identifier": "COM-6", "completed_at": f"{DAY}T14:00:00Z"},
    ]
    history = [
        {
            "issue_id": "COM-1",
            "field": "label",
            "old_value": None,
            "new_value": "agent:macbook",
            "at": f"{DAY}T09:00:00Z",
        },
        {
            "issue_id": "COM-6",
            "field": "lane",
            "old_value": "homelab",
            "new_value": "agent:mac2",
            "at": f"{DAY}T09:30:00Z",
        },
    ]
    with (
        patch.object(
            main.mnemosyne_client, "get_issues", AsyncMock(return_value=issues)
        ),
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

    assert report["lane_throughput"] == {
        "homelab": 1,
        "mac2": 2,
        "mac3": 1,
        "macbook": 1,
    }
    assert report["metrics"]["lane_throughput"] == report["lane_throughput"]
    assert report["metrics"]["completed"] == 5
    assert report["day"] == DAY


def test_compute_lane_throughput_handles_history_state_done_and_empty_day():
    history = [
        {
            "issue_id": "COM-7",
            "field": "label",
            "old_value": None,
            "new_value": "agent:mac3",
            "at": f"{DAY}T08:00:00Z",
        },
        {
            "issue_id": "COM-7",
            "field": "state",
            "old_value": "In Progress",
            "new_value": "Done",
            "at": f"{DAY}T12:00:00Z",
        },
        {
            "issue_id": "COM-8",
            "field": "lane",
            "old_value": "homelab",
            "new_value": "macbook",
            "at": f"{DAY}T09:00:00Z",
        },
        {
            "issue_id": "COM-8",
            "field": "state",
            "old_value": "In Progress",
            "new_value": "Done",
            "at": f"{PREVIOUS_DAY}T12:00:00Z",
        },
    ]
    assert retro.compute_lane_throughput(history=history, day=DAY) == {"mac3": 1}
    assert retro.lane_throughput is retro.compute_lane_throughput
    assert retro.compute_lane_throughput(history=history, day=None) == {}
    assert retro.compute_lane_throughput(issues=[], history=[], day="2026-12-16") == {}
