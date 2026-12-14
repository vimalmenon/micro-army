import asyncio

from unittest.mock import AsyncMock, patch

from po import build_coverage_gaps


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
    assert [item["identifier"] for item in result["epics_missing_ac"]] == ["COM-30"]
    assert "COM-10" not in {
        item["identifier"] for item in result["empty_epics"]
    }
    assert "COM-10" not in {
        item["identifier"] for item in result["epics_missing_ac"]
    }
    assert "COM-40" not in {
        item["identifier"] for item in result["empty_epics"]
    }
    assert "COM-40" not in {
        item["identifier"] for item in result["epics_missing_ac"]
    }
    assert "COM-50" not in {
        item["identifier"] for item in result["orphans"]
    }
    assert result["summary"] == {
        "orphans": len(result["orphans"]),
        "empty_epics": len(result["empty_epics"]),
        "epics_missing_ac": len(result["epics_missing_ac"]),
        "total": len(result["orphans"])
        + len(result["empty_epics"])
        + len(result["epics_missing_ac"]),
    }


def test_build_coverage_gaps_empty_backlog():
    with patch("po.get_backlog", new=AsyncMock(return_value=[])):
        result = asyncio.run(build_coverage_gaps())

    assert result == {
        "orphans": [],
        "empty_epics": [],
        "epics_missing_ac": [],
        "summary": {
            "orphans": 0,
            "empty_epics": 0,
            "epics_missing_ac": 0,
            "total": 0,
        },
    }


def test_coverage_gaps_route(client):
    result = {
        "orphans": [],
        "empty_epics": [],
        "epics_missing_ac": [],
        "summary": {
            "orphans": 0,
            "empty_epics": 0,
            "epics_missing_ac": 0,
            "total": 0,
        },
    }

    with patch(
        "sophia_routes.build_coverage_gaps",
        new=AsyncMock(return_value=result),
    ):
        response = client.get("/po/coverage-gaps")

    assert response.status_code == 200
    assert response.json()["summary"] == result["summary"]
