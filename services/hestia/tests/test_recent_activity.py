import asyncio
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from athena_client import UpstreamError
from po import recent_activity
from sophia_models import InProgressItem, InProgressResponse

PATH = "/po/recent-activity"
PICKED = "2026-12-16T08:00:00Z"
FINISHED = "2026-12-16T09:00:00Z"


def test_recent_activity_sorts_and_projects_attributed_stories():
    stories = [
        {
            "identifier": "COM-3",
            "title": "Picked",
            "picked_at": PICKED,
            "picked_by_agent": "homelab",
        },
        {"identifier": "COM-4", "title": "Unrelated", "completed_at": FINISHED},
        {
            "identifier": "COM-5",
            "title": "Legacy",
            "picked_by_agent": "other",
            "started_at": PICKED,
        },
        {
            "identifier": "COM-1",
            "title": "Finished",
            "state": "Done",
            "priority": 2,
            "picked_at": PICKED,
            "finished_at": FINISHED,
            "picked_by_agent": "homelab",
            "finished_by_agent": "macbook",
            "url": "https://example.com/COM-1",
        },
        {
            "identifier": "COM-2",
            "title": "Legacy finished",
            "finished_by_agent": "other",
            "completed_at": FINISHED,
        },
        {
            "identifier": "COM-6",
            "title": "Unknown date",
            "picked_by_agent": "other",
            "picked_at": "",
        },
        {
            "identifier": "COM-0",
            "title": "Picked again",
            "picked_at": FINISHED,
            "finished_at": PICKED,
        },
    ]
    with patch("po.get_backlog", new=AsyncMock(return_value=stories)):
        result = asyncio.run(recent_activity())

    again, finished, legacy_finished, picked, legacy, undated = result["items"]
    assert [item["identifier"] for item in result["items"]] == [
        "COM-0",
        "COM-1",
        "COM-2",
        "COM-3",
        "COM-5",
        "COM-6",
    ]
    assert again["event"] == "finished"
    assert finished == {**stories[3], "agent": "macbook", "event": "finished"}
    assert picked["agent"] == "homelab"
    assert picked["event"] == "picked"
    assert picked["finished_at"] is picked["finished_by_agent"] is None
    for item in (legacy_finished, legacy, undated):
        assert item["agent"] == "other"
        assert item["picked_at"] is item["finished_at"] is item["event"] is None
    assert datetime.fromisoformat(result["computed_at"]).utcoffset() == timedelta(0)


@pytest.mark.parametrize(
    "limit, expected", [(0, 1), (1, 1), (999, 50), ("3", 3), ("abc", 10)]
)
def test_recent_activity_clamps_limit(limit, expected):
    stories = [
        {"identifier": f"COM-{n:02}", "title": "Picked", "picked_at": PICKED}
        for n in reversed(range(60))
    ]
    with patch("po.get_backlog", new=AsyncMock(return_value=stories)):
        result = asyncio.run(recent_activity(limit))

    assert [item["identifier"] for item in result["items"]] == [
        f"COM-{n:02}" for n in range(expected)
    ]


def test_recent_activity_propagates_upstream_error():
    with (
        patch("po.get_backlog", new=AsyncMock(side_effect=UpstreamError("offline"))),
        pytest.raises(UpstreamError, match="offline"),
    ):
        asyncio.run(recent_activity())


@pytest.mark.parametrize("query, limit", [("", 10), ("?limit=3", 3)])
def test_admin_recent_activity_route(client, admin_headers, query, limit):
    item = {
        "identifier": "COM-1",
        "title": "Finished",
        "state": "Done",
        "priority": 2,
        "picked_at": PICKED,
        "finished_at": FINISHED,
        "picked_by_agent": "homelab",
        "finished_by_agent": "macbook",
        "agent": "macbook",
        "event": "finished",
        "url": "https://example.com/COM-1",
    }
    data = {"items": [item], "computed_at": FINISHED}
    with patch(
        "sophia_routes.recent_activity", new=AsyncMock(return_value=data)
    ) as activity:
        response = client.get(PATH + query, headers=admin_headers)

    assert response.status_code == 200
    assert response.json() == data
    activity.assert_awaited_once_with(limit=limit)


def test_recent_activity_rejects_non_admin(client, non_admin_headers):
    with patch("sophia_routes.recent_activity", new=AsyncMock()) as activity:
        response = client.get(PATH, headers=non_admin_headers)

    assert response.status_code == 403
    activity.assert_not_awaited()


def test_recent_activity_upstream_failure_returns_502(client, admin_headers):
    with patch(
        "sophia_routes.recent_activity",
        new=AsyncMock(side_effect=UpstreamError("offline")),
    ):
        response = client.get(PATH, headers=admin_headers)

    assert response.status_code == 502
    assert response.json() == {"detail": "offline"}


def test_in_progress_response_shape_is_unchanged():
    assert set(InProgressItem.model_fields) == {
        "identifier",
        "title",
        "state",
        "priority",
        "parent",
        "url",
        "agent",
        "started_at",
        "grooming_started_at",
        "grooming_completed_at",
    }
    assert set(InProgressResponse.model_fields) == {"items", "computed_at", "stale"}
