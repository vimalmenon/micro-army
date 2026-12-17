import asyncio
import random
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import pytest
from po import build_pick_reason, suggest_next

WEIGHTED_ALLOCATIONS = {"admin": 95, "vimalmenon": 3, "completeautomate": 2}
EMPTY_REASONING = {
    "pick_reason": "",
    "allocation_weighted": False,
    "ready_only": False,
    "sequencing_conflict": False,
}


def _story(identifier, title, *, state="Ready", parent=None, priority=2):
    return {
        "identifier": identifier,
        "title": title,
        "state": state,
        "parent": parent,
        "priority": priority,
    }


def _suggest(backlog, recommendation="", allocations=None):
    with (
        patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
        patch("po.list_story_features", new=AsyncMock(return_value={})),
        patch("po.generate_text", new=AsyncMock(return_value=recommendation)),
        patch("po.analysis_for_story", new=AsyncMock(return_value=None)),
        patch("po.get_active_focus_area", new=AsyncMock(return_value=None)),
        patch("po.get_focus", new=AsyncMock(return_value=None)),
        patch("po.oracle_focus", new=AsyncMock(return_value={})),
        patch("po.get_allocations", new=AsyncMock(return_value=allocations)),
    ):
        return asyncio.run(suggest_next(rng=random.Random(0)))


def test_build_pick_reason_variants():
    assert (
        build_pick_reason(
            ready_only=False, allocation_weighted=True, sequencing_conflict=True
        )
        == ""
    )
    assert build_pick_reason(
        ready_only=True, allocation_weighted=True, sequencing_conflict=False
    ) == (
        "Only unstarted Ready story; weighted by profile allocation; "
        "no sequencing conflict"
    )
    assert build_pick_reason(
        ready_only=True,
        allocation_weighted=False,
        sequencing_conflict=True,
        ux_first=True,
    ) == (
        "Only unstarted Ready story; UX story prioritized; "
        "ranked by priority and LLM recommendation; sequencing conflict flagged"
    )


def test_suggest_next_allocation_weighted_ready_only_reasoning():
    backlog = [
        _story("COM-A", "[admin] Story A", priority=3),
        _story("COM-B", "[vimalmenon] Story B", priority=2),
    ]

    result = _suggest(backlog, "Recommend COM-B", WEIGHTED_ALLOCATIONS)

    assert result["allocation_weighted"] is True
    assert result["ready_only"] is True
    assert result["sequencing_conflict"] is False
    assert result["pick_reason"] == (
        "Only unstarted Ready story; weighted by profile allocation; "
        "no sequencing conflict"
    )
    assert result["backlog"][0]["identifier"] == "COM-A"
    assert result["recommendation"] == "Recommend COM-B"


def test_suggest_next_ready_only_gate_and_pick_reason():
    backlog = [
        _story("COM-1", "Ready story"),
        *(
            _story(f"COM-{index}", "Ineligible story", state=state)
            for index, state in enumerate(("Todo", "Backlog", "In Progress", None), 2)
        ),
    ]

    result = _suggest(backlog, "Pick COM-1")

    assert [story["identifier"] for story in result["backlog"]] == ["COM-1"]
    assert result["ready_only"] is True
    assert result["allocation_weighted"] is False
    assert result["sequencing_conflict"] is False
    assert result["pick_reason"] == (
        "Only unstarted Ready story; ranked by priority and LLM recommendation; "
        "no sequencing conflict"
    )


def test_suggest_next_sequencing_conflict_flagged():
    backlog = [
        _story("MAIN-A", "Main story A", state="In Progress"),
        _story("MAIN-A-1", "Child story", parent="MAIN-A"),
        _story("COM-STANDALONE", "[admin] Other story"),
    ]

    result = _suggest(backlog, "Pick COM-STANDALONE", WEIGHTED_ALLOCATIONS)

    assert result["backlog"][0]["identifier"] == "COM-STANDALONE"
    assert result["sequencing_conflict"] is True
    assert result["allocation_weighted"] is True
    assert "sequencing conflict flagged" in result["pick_reason"]
    assert "no sequencing conflict" not in result["pick_reason"]


def test_suggest_next_no_sequencing_conflict_when_pick_is_started_main_child():
    backlog = [
        _story("MAIN-A", "Main story A", state="In Progress"),
        _story("MAIN-A-1", "[admin] Child story", parent="MAIN-A"),
        _story("COM-STANDALONE", "Other story"),
    ]

    result = _suggest(backlog, "Pick MAIN-A-1", WEIGHTED_ALLOCATIONS)

    assert result["backlog"][0]["identifier"] == "MAIN-A-1"
    assert result["allocation_weighted"] is True
    assert result["sequencing_conflict"] is False
    assert result["pick_reason"].endswith("no sequencing conflict")


def test_suggest_next_ux_reason_follows_the_final_pick():
    ux = _story("COM-UX", "UX: Review onboarding")
    backlog = [
        _story("MAIN-A", "Main story A", state="In Progress"),
        _story("MAIN-A-1", "Child story", parent="MAIN-A"),
        ux,
    ]

    result = _suggest(backlog)

    assert [s["identifier"] for s in result["backlog"]] == ["MAIN-A-1", "COM-UX"]
    assert result["allocation_weighted"] is False
    assert "UX story prioritized" not in result["pick_reason"]
    assert result["pick_reason"].endswith("no sequencing conflict")

    result = _suggest([_story("COM-OTHER", "Other story"), ux])

    assert result["backlog"][0]["identifier"] == "COM-UX"
    assert "UX story prioritized" in result["pick_reason"]


def test_suggest_next_empty_backlog_reasoning_defaults():
    result = _suggest([])

    assert result["backlog"] == []
    assert {key: result[key] for key in EMPTY_REASONING} == EMPTY_REASONING


def test_suggest_next_route_returns_reasoning_fields(client, admin_headers):
    reasoning = {
        "pick_reason": (
            "Only unstarted Ready story; weighted by profile allocation; "
            "sequencing conflict flagged"
        ),
        "allocation_weighted": True,
        "ready_only": True,
        "sequencing_conflict": True,
    }
    snapshot = {
        "recommendation": "Pick COM-1 to finish the release.",
        "backlog": [{"identifier": "COM-1", "title": "[admin] Story A"}],
        "computed_at": datetime.now(timezone.utc).isoformat(),
        **reasoning,
    }

    with patch(
        "sophia_routes.load_suggest_snapshot", new=AsyncMock(return_value=snapshot)
    ):
        response = client.post("/po/suggest-next", headers=admin_headers)

    assert response.status_code == 200
    body = response.json()
    assert body["stale"] is False
    assert body["recommendation"] == snapshot["recommendation"]
    assert {key: body[key] for key in reasoning} == reasoning


@pytest.mark.parametrize("snapshot_exists", [True, False], ids=["legacy", "missing"])
def test_suggest_next_route_missing_reasoning_fields_fail_soft(
    client, admin_headers, snapshot_exists
):
    snapshot = (
        {
            "recommendation": "Legacy recommendation",
            "computed_at": datetime.now(timezone.utc).isoformat(),
        }
        if snapshot_exists
        else None
    )
    with patch(
        "sophia_routes.load_suggest_snapshot", new=AsyncMock(return_value=snapshot)
    ):
        response = client.post("/po/suggest-next", headers=admin_headers)

    assert response.status_code == 200
    body = response.json()
    assert body["stale"] is not snapshot_exists
    assert {key: body[key] for key in EMPTY_REASONING} == EMPTY_REASONING
