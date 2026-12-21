import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import pytest
from athena_client import UpstreamError
from po import assign_story_to_epic, build_coverage_gaps


def test_build_coverage_gaps():
    backlog = [
        {
            "identifier": "COM-1",
            "title": "Orphan without parent",
            "state": "Todo",
            "priority": 3,
            "parent": None,
        },
        {
            "identifier": "COM-2",
            "title": "Orphan with unknown parent",
            "state": "Todo",
            "priority": 2,
            "parent": "COM-999",
        },
        {
            "identifier": "COM-10",
            "title": "Covered epic",
            "state": "Todo",
            "priority": 1,
            "description": "Includes acceptance criteria.",
        },
        {
            "identifier": "COM-11",
            "title": "Covered story",
            "state": "Todo",
            "parent": "COM-10",
        },
        {
            "identifier": "COM-20",
            "title": "Empty epic",
            "state": "Todo",
            "priority": 3,
        },
        {
            "identifier": "COM-21",
            "title": "Done child",
            "state": "Done",
            "parent": "COM-20",
        },
        {
            "identifier": "COM-30",
            "title": "Epic missing AC",
            "state": "Todo",
            "description": "Needs refinement.",
        },
        {
            "identifier": "COM-31",
            "title": "Active child",
            "state": "Todo",
            "parent": "COM-30",
        },
        {
            "identifier": "COM-40",
            "title": "Done epic",
            "state": "Done",
            "description": "",
        },
        {
            "identifier": "COM-41",
            "title": "Done child of done epic",
            "state": "Done",
            "parent": "COM-40",
        },
        {
            "identifier": "COM-50",
            "title": "Done orphan",
            "state": "Done",
            "parent": None,
        },
    ]

    with patch("po.get_backlog", new=AsyncMock(return_value=backlog)):
        result = asyncio.run(build_coverage_gaps())

    assert [item["identifier"] for item in result["orphans"]] == ["COM-2", "COM-1"]
    assert [item["identifier"] for item in result["empty_epics"]] == ["COM-20"]
    assert result["stale_epics"] == []
    assert [item["identifier"] for item in result["epics_missing_ac"]] == ["COM-30"]
    assert [item["identifier"] for item in result["epics"]] == [
        "COM-10",
        "COM-20",
        "COM-30",
    ]
    assert "COM-10" not in {item["identifier"] for item in result["empty_epics"]}
    assert "COM-10" not in {item["identifier"] for item in result["epics_missing_ac"]}
    assert "COM-40" not in {item["identifier"] for item in result["empty_epics"]}
    assert "COM-40" not in {item["identifier"] for item in result["epics_missing_ac"]}
    assert "COM-50" not in {item["identifier"] for item in result["orphans"]}
    assert result["summary"] == {
        "orphans": len(result["orphans"]),
        "empty_epics": len(result["empty_epics"]),
        "stale_epics": len(result["stale_epics"]),
        "epics_missing_ac": len(result["epics_missing_ac"]),
        "total": len(result["orphans"])
        + len(result["empty_epics"])
        + len(result["stale_epics"])
        + len(result["epics_missing_ac"]),
    }


def test_build_coverage_gaps_flags_stale_epics_with_threshold_and_timezones():
    backlog = [
        {
            "identifier": "COM-10",
            "title": "Just stale epic",
            "state": "Todo",
            "priority": 1,
            "description": "acceptance criteria",
        },
        {
            "identifier": "COM-11",
            "title": "Child",
            "state": "Todo",
            "parent": "COM-10",
            "updated_at": "2025-12-31T23:59:59Z",
        },
        {
            "identifier": "COM-20",
            "title": "Exact cutoff epic",
            "state": "Todo",
            "priority": 2,
            "description": "acceptance criteria",
        },
        {
            "identifier": "COM-21",
            "title": "Child",
            "state": "Todo",
            "parent": "COM-20",
            "updated_at": "2026-01-01T00:00:00Z",
        },
        {
            "identifier": "COM-30",
            "title": "Offset timezone epic",
            "state": "Todo",
            "priority": 3,
            "description": "acceptance criteria",
        },
        {
            "identifier": "COM-31",
            "title": "Child",
            "state": "In Progress",
            "parent": "COM-30",
            "updated_at": "2026-01-10T08:00:00+08:00",
        },
        {
            "identifier": "COM-40",
            "title": "No timestamp epic",
            "state": "Todo",
            "priority": 4,
            "description": "acceptance criteria",
        },
        {
            "identifier": "COM-41",
            "title": "Child",
            "state": "Todo",
            "parent": "COM-40",
            "updated_at": "not-a-date",
        },
        {
            "identifier": "COM-50",
            "title": "Naive timestamp epic",
            "state": "Todo",
            "priority": 5,
            "description": "acceptance criteria",
        },
        {
            "identifier": "COM-51",
            "title": "Old active child",
            "state": "Todo",
            "parent": "COM-50",
            "updatedAt": "2025-12-01T00:00:00",
        },
        {
            "identifier": "COM-52",
            "title": "Recent done child ignored",
            "state": "Done",
            "parent": "COM-50",
            "updated_at": "2026-01-20T00:00:00Z",
        },
        {
            "identifier": "COM-60",
            "title": "Labeled empty epic",
            "state": "Todo",
            "priority": 6,
            "labels": ["epic"],
        },
        {
            "identifier": "COM-70",
            "title": "Orphan story",
            "state": "Todo",
            "priority": 7,
            "parent": "COM-999",
        },
    ]
    now = datetime(2026, 1, 31, tzinfo=timezone.utc)
    with patch("po.get_backlog", new=AsyncMock(return_value=backlog)):
        result = asyncio.run(build_coverage_gaps(now=now))

    assert [item["identifier"] for item in result["stale_epics"]] == [
        "COM-10",
        "COM-50",
    ]
    stale_10 = result["stale_epics"][0]
    assert stale_10["detail"] == "stale child stories (last activity 2025-12-31)"
    stale_50 = result["stale_epics"][1]
    assert stale_50["detail"] == "stale child stories (last activity 2025-12-01)"
    assert [item["identifier"] for item in result["empty_epics"]] == ["COM-60"]
    assert [item["identifier"] for item in result["orphans"]] == ["COM-70"]
    assert {item["identifier"] for item in result["epics"]} == {
        "COM-10",
        "COM-20",
        "COM-30",
        "COM-40",
        "COM-50",
        "COM-60",
    }
    assert result["summary"] == {
        "orphans": 1,
        "empty_epics": 1,
        "stale_epics": 2,
        "epics_missing_ac": 0,
        "total": 4,
    }


def test_stale_epics_can_overlap_with_missing_ac():
    backlog = [
        {"identifier": "COM-1", "title": "Epic", "state": "Todo", "priority": 1},
        {
            "identifier": "COM-2",
            "title": "Child",
            "state": "Todo",
            "parent": "COM-1",
            "updated_at": "2025-01-01T00:00:00Z",
        },
    ]
    with patch("po.get_backlog", new=AsyncMock(return_value=backlog)):
        result = asyncio.run(
            build_coverage_gaps(now=datetime(2026, 1, 31, tzinfo=timezone.utc))
        )

    assert [item["identifier"] for item in result["stale_epics"]] == ["COM-1"]
    assert [item["identifier"] for item in result["epics_missing_ac"]] == ["COM-1"]
    assert result["summary"]["total"] == 2


def test_build_coverage_gaps_empty_backlog():
    with patch("po.get_backlog", new=AsyncMock(return_value=[])):
        result = asyncio.run(build_coverage_gaps())

    assert result == {
        "orphans": [],
        "empty_epics": [],
        "stale_epics": [],
        "epics_missing_ac": [],
        "epics": [],
        "summary": {
            "orphans": 0,
            "empty_epics": 0,
            "stale_epics": 0,
            "epics_missing_ac": 0,
            "total": 0,
        },
    }


def _assignment_backlog():
    return [
        {"identifier": "COM-1", "title": "Orphan", "state": "Todo", "parent": None},
        {
            "identifier": "COM-2",
            "title": "Dangling parent orphan",
            "state": "Todo",
            "parent": "COM-999",
        },
        {
            "identifier": "COM-3",
            "title": "Closed orphan",
            "state": "Done",
            "parent": None,
        },
        {
            "identifier": "COM-10",
            "title": "Active epic",
            "state": "Todo",
            "description": "acceptance criteria",
        },
        {
            "identifier": "COM-11",
            "title": "Child already covered",
            "state": "Todo",
            "parent": "COM-10",
        },
        {
            "identifier": "COM-20",
            "title": "Other active epic",
            "state": "Todo",
            "description": "acceptance criteria",
        },
        {
            "identifier": "COM-21",
            "title": "Other child",
            "state": "Todo",
            "parent": "COM-20",
        },
        {
            "identifier": "COM-30",
            "title": "Closed epic",
            "state": "Done",
            "description": "acceptance criteria",
        },
        {
            "identifier": "COM-31",
            "title": "Closed epic child",
            "state": "Done",
            "parent": "COM-30",
        },
        {
            "identifier": "COM-40",
            "title": "Nested epic",
            "state": "Todo",
            "parent": "COM-10",
        },
        {
            "identifier": "COM-41",
            "title": "Nested epic child",
            "state": "Todo",
            "parent": "COM-40",
        },
    ]


def test_assign_story_to_epic_assigns_active_orphan_and_repairs_dangling_parent():
    update = AsyncMock(return_value={"identifier": "COM-1"})
    with patch(
        "po.get_backlog", new=AsyncMock(return_value=_assignment_backlog())
    ), patch("po.update_issue", new=update):
        result = asyncio.run(assign_story_to_epic(" COM-1 ", " COM-10 "))

    assert result == {"identifier": "COM-1", "epic_identifier": "COM-10"}
    update.assert_awaited_once_with("COM-1", parent_id="COM-10")

    update.reset_mock()
    with patch(
        "po.get_backlog", new=AsyncMock(return_value=_assignment_backlog())
    ), patch("po.update_issue", new=update):
        result = asyncio.run(assign_story_to_epic("COM-2", "COM-20"))

    assert result == {"identifier": "COM-2", "epic_identifier": "COM-20"}
    update.assert_awaited_once_with("COM-2", parent_id="COM-20")


@pytest.mark.parametrize(
    ("story_id", "epic_id", "message"),
    [
        ("", "COM-10", "story identifier is required"),
        ("COM-1", "  ", "epic identifier is required"),
        ("COM-10", "COM-10", "cannot be assigned to itself"),
        ("COM-999", "COM-10", "unknown story"),
        ("COM-1", "COM-999", "unknown epic"),
        ("COM-10", "COM-20", "epics cannot be assigned as child stories"),
        ("COM-3", "COM-10", "is closed"),
        ("COM-1", "COM-11", "not a recognized epic"),
        ("COM-1", "COM-30", "is closed"),
        ("COM-11", "COM-20", "already has an epic"),
        ("COM-1", "COM-40", "must be top-level"),
    ],
)
def test_assign_story_to_epic_rejects_invalid_inputs_without_writing(
    story_id, epic_id, message
):
    update = AsyncMock()
    with patch(
        "po.get_backlog", new=AsyncMock(return_value=_assignment_backlog())
    ), patch("po.update_issue", new=update):
        with pytest.raises(ValueError, match=message):
            asyncio.run(assign_story_to_epic(story_id, epic_id))

    update.assert_not_awaited()


def test_coverage_gaps_route(client):
    result = {
        "orphans": [],
        "empty_epics": [],
        "stale_epics": [
            {
                "identifier": "COM-1",
                "title": "Stale epic",
                "state": "Todo",
                "priority": 2,
                "url": None,
                "detail": "stale child stories (last activity 2025-12-01)",
            }
        ],
        "epics_missing_ac": [],
        "epics": [
            {
                "identifier": "COM-1",
                "title": "Stale epic",
                "state": "Todo",
                "priority": 2,
            }
        ],
        "summary": {
            "orphans": 0,
            "empty_epics": 0,
            "stale_epics": 1,
            "epics_missing_ac": 0,
            "total": 1,
        },
    }

    with patch(
        "sophia_routes.build_coverage_gaps",
        new=AsyncMock(return_value=result),
    ):
        response = client.get("/po/coverage-gaps")

    assert response.status_code == 200
    assert response.json()["summary"] == result["summary"]
    assert response.json()["stale_epics"][0]["identifier"] == "COM-1"
    assert response.json()["epics"][0]["identifier"] == "COM-1"


def test_assign_story_to_epic_route(client):
    assign = AsyncMock(
        return_value={"identifier": "COM-1", "epic_identifier": "COM-10"}
    )
    with patch("sophia_routes.assign_story_to_epic", new=assign):
        response = client.post(
            "/po/stories/COM-1/assign-epic",
            json={"epic_identifier": "COM-10"},
        )

    assert response.status_code == 200
    assert response.json() == {"identifier": "COM-1", "epic_identifier": "COM-10"}
    assign.assert_awaited_once_with("COM-1", "COM-10")


def test_assign_story_to_epic_route_errors(client):
    with patch(
        "sophia_routes.assign_story_to_epic",
        new=AsyncMock(side_effect=ValueError("unknown epic")),
    ):
        response = client.post(
            "/po/stories/COM-1/assign-epic",
            json={"epic_identifier": "COM-999"},
        )
    assert response.status_code == 400
    assert response.json()["detail"] == "unknown epic"

    with patch(
        "sophia_routes.assign_story_to_epic",
        new=AsyncMock(side_effect=UpstreamError("backend down")),
    ):
        response = client.post(
            "/po/stories/COM-1/assign-epic",
            json={"epic_identifier": "COM-10"},
        )
    assert response.status_code == 502
    assert "backend down" in response.json()["detail"]


def test_assign_story_to_epic_route_requires_admin(client, non_admin_headers):
    with patch(
        "sophia_routes.assign_story_to_epic",
        new=AsyncMock(
            return_value={"identifier": "COM-1", "epic_identifier": "COM-10"}
        ),
    ):
        response = client.post(
            "/po/stories/COM-1/assign-epic",
            headers=non_admin_headers,
            json={"epic_identifier": "COM-10"},
        )

    assert response.status_code == 403


def test_build_coverage_gaps_handles_malformed_items_and_naive_now():
    backlog = [
        None,
        {"identifier": None, "state": "Todo"},
        {
            "identifier": "COM-1",
            "title": "Non-list labels",
            "state": "Todo",
            "labels": "epic",
            "priority": "high",
        },
        {
            "identifier": "COM-2",
            "title": "Labeled epic",
            "state": "Todo",
            "labels": ["split-epic"],
            "priority": 1,
            "description": "acceptance criteria",
        },
        {
            "identifier": "COM-3",
            "title": "Old child",
            "state": "Todo",
            "parent": "COM-2",
            "updated_at": "2025-02-01T00:00:00Z",
        },
    ]
    with patch("po.get_backlog", new=AsyncMock(return_value=backlog)):
        result = asyncio.run(build_coverage_gaps(now=datetime(2026, 1, 31)))

    assert [item["identifier"] for item in result["orphans"]] == ["COM-1"]
    assert [item["identifier"] for item in result["stale_epics"]] == ["COM-2"]
    assert [item["identifier"] for item in result["epics"]] == ["COM-2"]
