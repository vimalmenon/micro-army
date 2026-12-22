import asyncio
import logging
import random
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from po import (
    _UNPICKABLE_STATES,
    CODING_PICKUP_STATES,
    _focus_feature_fail_soft,
    build_pick_reason,
    build_ranking_factors,
    suggest_next,
    weighted_pick,
)

WEIGHTED_ALLOCATIONS = {"admin": 95, "vimalmenon": 3, "completeautomate": 2}
EMPTY_REASONING = {
    "pick_reason": "",
    "allocation_weighted": False,
    "ready_only": False,
    "sequencing_conflict": False,
}


def _story(identifier, title, *, state="Ready", parent=None, priority=2):
    labels = []
    lowered = title.casefold()
    for profile in ("admin", "vimalmenon", "completeautomate"):
        if lowered.startswith(f"[{profile}]"):
            labels.append(f"profile:{profile}")
            break
    return {
        "identifier": identifier,
        "title": title,
        "labels": labels,
        "state": state,
        "parent": parent,
        "priority": priority,
    }


def _suggest(
    backlog, recommendation="", allocation_reader=None, *, rng=None, usage_recorder=None
):
    with (
        patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
        patch("po.list_story_features", new=AsyncMock(return_value={})),
        patch("po.generate_text", new=AsyncMock(return_value=recommendation)),
        patch("po.analysis_for_story", new=AsyncMock(return_value=None)),
        patch("po.get_active_focus_area", new=AsyncMock(return_value=None)),
        patch("po.get_focus", new=AsyncMock(return_value=None)),
        patch("po.oracle_focus", new=AsyncMock(return_value={})),
        patch("po.record_profile_usage", new=usage_recorder or AsyncMock()),
        patch(
            "po.get_allocations",
            new=allocation_reader or AsyncMock(return_value=None),
        ),
    ):
        return asyncio.run(suggest_next(rng=rng or random.Random(0)))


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


def test_suggest_next_allocation_weighted_ready_only_reasoning(caplog):
    backlog = [
        _story("COM-A", "[admin] Story A", parent="MAIN", priority=3),
        _story("COM-B", "[vimalmenon] Story B", parent="MAIN", priority=2),
    ]

    allocation_reader = AsyncMock(return_value=WEIGHTED_ALLOCATIONS)
    rng = random.Random(0)
    with (
        caplog.at_level(logging.INFO, logger="po"),
        patch("po.weighted_pick", wraps=weighted_pick) as pick,
    ):
        result = _suggest(backlog, "Recommend COM-B", allocation_reader, rng=rng)

    allocation_reader.assert_awaited_once_with()
    pick.assert_called_once()
    assert pick.call_args.args[1:] == (WEIGHTED_ALLOCATIONS, rng)
    assert "scope profile allocations" in caplog.text
    assert result["allocation_weighted"] is True
    assert result["ready_only"] is True
    assert result["sequencing_conflict"] is False
    assert result["pick_reason"] == (
        "Only unstarted Ready story; weighted by profile allocation; "
        "no sequencing conflict"
    )
    assert result["backlog"][0]["identifier"] == "COM-A"
    assert result["recommendation"] == "Recommend COM-B"


def test_suggest_next_records_selected_profile_usage(caplog):
    backlog = [
        _story("COM-1", "[admin] Do a thing", parent="MAIN"),
        _story("COM-2", "[vimalmenon] Other story", parent="MAIN"),
    ]
    rec = AsyncMock()
    with caplog.at_level(logging.INFO, logger="po"):
        result = _suggest(
            backlog,
            "Recommend COM-2",
            allocation_reader=AsyncMock(return_value=WEIGHTED_ALLOCATIONS),
            usage_recorder=rec,
        )

    assert result["backlog"][0]["identifier"] == "COM-1"
    rec.assert_awaited_once_with("admin", "po_pick")
    assert ("po", logging.INFO, "po: recorded po_pick usage for profile admin") in (
        caplog.record_tuples
    )


def test_suggest_next_profile_usage_failure_is_best_effort(caplog):
    rec = AsyncMock(side_effect=RuntimeError("clio unavailable"))
    with caplog.at_level(logging.ERROR, logger="po"):
        result = _suggest(
            [_story("COM-1", "[admin] Do a thing", parent="MAIN")],
            usage_recorder=rec,
        )

    assert result["backlog"][0]["identifier"] == "COM-1"
    rec.assert_awaited_once_with("admin", "po_pick")
    assert (
        "po",
        logging.ERROR,
        "po: scope profile usage recording failed: clio unavailable",
    ) in caplog.record_tuples


def test_suggest_next_skips_usage_for_untagged_selection():
    backlog = [
        _story("COM-1", "[admin] Do a thing", parent="MAIN"),
        _story("COM-2", "Plain story", parent="MAIN"),
    ]
    rec = AsyncMock()

    result = _suggest(backlog, "Recommend COM-2", usage_recorder=rec)

    assert result["backlog"][0]["identifier"] == "COM-2"
    rec.assert_not_awaited()


def test_suggest_next_allocation_read_failure_falls_back_to_llm_order(caplog):
    backlog = [
        _story("COM-1", "[admin] Story A", parent="MAIN", priority=2),
        _story("COM-2", "[vimalmenon] Story B", parent="MAIN", priority=3),
    ]
    allocation_reader = AsyncMock(side_effect=RuntimeError("clio unavailable"))
    with (
        caplog.at_level(logging.ERROR, logger="po"),
        patch("po.weighted_pick") as pick,
    ):
        result = _suggest(backlog, "Recommend COM-2", allocation_reader)

    allocation_reader.assert_awaited_once_with()
    pick.assert_not_called()
    assert result["allocation_weighted"] is False
    assert [story["identifier"] for story in result["backlog"]] == ["COM-2", "COM-1"]
    assert all(
        story["factors"]["allocation_weight"] is None for story in result["backlog"]
    )
    assert "get_allocations failed, falling back to unweighted selection" in caplog.text
    assert "clio unavailable" in caplog.text


def test_suggest_next_filters_ineligible_states_before_weighting():
    ready = _story("COM-1", "[admin] Ready story", parent="MAIN")
    backlog = [
        ready,
        *(
            _story(f"COM-{index}", f"[admin] {state} story", state=state, parent="MAIN")
            for index, state in enumerate(
                ("Blocked", "Done", "Todo", "Canceled", "Archived"), 2
            )
        ),
    ]

    with patch("po.weighted_pick", wraps=weighted_pick) as pick:
        result = _suggest(
            backlog, allocation_reader=AsyncMock(return_value=WEIGHTED_ALLOCATIONS)
        )

    pick.assert_called_once()
    assert [story["identifier"] for story in pick.call_args.args[0]] == ["COM-1"]
    assert [story["identifier"] for story in result["backlog"]] == ["COM-1"]
    assert CODING_PICKUP_STATES == frozenset({"Ready"})
    assert {"Blocked", "Done"} <= _UNPICKABLE_STATES
    assert "Ready" not in _UNPICKABLE_STATES


def test_suggest_next_ready_only_gate_and_pick_reason():
    backlog = [
        _story("COM-1", "Ready story", parent="MAIN"),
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


def test_suggest_next_excludes_non_compliant_orphan_story():
    backlog = [
        _story("MAIN-A", "Main story A", state="In Progress"),
        _story("MAIN-A-1", "Child story", parent="MAIN-A"),
        _story("COM-ORPHAN", "[admin] Orphan story"),
    ]

    result = _suggest(
        backlog, "Pick COM-ORPHAN", AsyncMock(return_value=WEIGHTED_ALLOCATIONS)
    )

    assert [story["identifier"] for story in result["backlog"]] == ["MAIN-A-1"]


def test_suggest_next_no_sequencing_conflict_when_pick_is_started_main_child():
    backlog = [
        _story("MAIN-A", "Main story A", state="In Progress"),
        _story("MAIN-A-1", "[admin] Child story", parent="MAIN-A"),
        _story("COM-STANDALONE", "Other story"),
    ]

    result = _suggest(
        backlog, "Pick MAIN-A-1", AsyncMock(return_value=WEIGHTED_ALLOCATIONS)
    )

    assert result["backlog"][0]["identifier"] == "MAIN-A-1"
    assert result["allocation_weighted"] is True
    assert result["sequencing_conflict"] is False
    assert result["pick_reason"].endswith("no sequencing conflict")


def test_suggest_next_ux_reason_follows_the_final_pick():
    ux = _story("COM-UX", "UX: Review onboarding", parent="MAIN-UX")

    result = _suggest([_story("COM-OTHER", "Other story", parent="MAIN-OTHER"), ux])

    assert result["backlog"][0]["identifier"] == "COM-UX"
    assert result["allocation_weighted"] is False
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


def test_build_ranking_factors():
    story = _story("COM-1", "[admin] Story A", parent="MAIN-A")
    story["created_at"] = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()

    assert build_ranking_factors(
        story,
        feature_map={"COM-1": "some-feature"},
        started_ids={"MAIN-A"},
        allocations=WEIGHTED_ALLOCATIONS,
        focus_feature="some-feature",
        ux=True,
    ) == {
        "ux": True,
        "focus_match": True,
        "started_main_story": True,
        "ready": True,
        "profile": "admin",
        "allocation_weight": WEIGHTED_ALLOCATIONS["admin"],
        "age_days": 2,
    }

    assert build_ranking_factors(
        _story("COM-2", "Plain story"),
        feature_map={},
        started_ids=set(),
        allocations=WEIGHTED_ALLOCATIONS,
        focus_feature=None,
        ux=False,
    ) == {
        "ux": False,
        "focus_match": False,
        "started_main_story": False,
        "ready": True,
        "profile": None,
        "allocation_weight": None,
        "age_days": None,
    }


def test_suggest_next_attaches_ranking_factors_to_each_backlog_item():
    admin_story = _story("COM-1", "[admin] Story A", parent="MAIN")
    admin_story["created_at"] = (
        datetime.now(timezone.utc) - timedelta(days=3)
    ).isoformat()

    result = _suggest(
        [admin_story, _story("COM-2", "Plain story", parent="MAIN")],
        allocation_reader=AsyncMock(return_value=WEIGHTED_ALLOCATIONS),
    )

    first, second = result["backlog"]
    assert first["factors"]["profile"] == "admin"
    assert first["factors"]["allocation_weight"] == WEIGHTED_ALLOCATIONS["admin"]
    assert first["factors"]["ux"] is False
    assert first["factors"]["age_days"] == 3
    assert second["factors"]["profile"] is None


def test_focus_factor_uses_focus_that_ordered_the_limited_backlog():
    backlog = [
        _story("COM-1", "Oracle task", parent="MAIN"),
        _story("COM-2", "PO task", parent="MAIN"),
    ]
    feature = "Product Owner"

    async def generate(*args):
        nonlocal feature
        feature = "Oracle"
        return "Pick COM-2"

    with (
        patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
        patch(
            "po.list_story_features",
            new=AsyncMock(return_value={"COM-1": "Oracle", "COM-2": "Product Owner"}),
        ),
        patch("po.generate_text", new=AsyncMock(side_effect=generate)),
        patch("po.analysis_for_story", new=AsyncMock(return_value=None)),
        patch("po.get_active_focus_area", new=AsyncMock(return_value="Focus")),
        patch(
            "po.get_active_focus_feature", new=AsyncMock(side_effect=lambda _: feature)
        ),
        patch("po.get_focus", new=AsyncMock(return_value=None)),
        patch("po.oracle_focus", new=AsyncMock(return_value={})),
        patch("po.get_allocations", new=AsyncMock(return_value=None)),
    ):
        [story] = asyncio.run(suggest_next(limit=1))["backlog"]

    assert story["identifier"] == "COM-2"
    assert story["factors"]["focus_match"] is True


@pytest.mark.parametrize("include_factors", [True, False], ids=["current", "legacy"])
def test_suggest_next_route_returns_ranking_factors(
    client, admin_headers, include_factors
):
    factors = {
        "ux": False,
        "focus_match": True,
        "started_main_story": False,
        "ready": True,
        "profile": "admin",
        "allocation_weight": WEIGHTED_ALLOCATIONS["admin"],
        "age_days": 3,
    }
    item = {"identifier": "COM-1", "title": "[admin] Story A"}
    if include_factors:
        item["factors"] = factors
    snapshot = {
        "recommendation": "Pick COM-1 to finish the release.",
        "backlog": [item],
        "computed_at": datetime.now(timezone.utc).isoformat(),
    }

    with patch(
        "sophia_routes.load_suggest_snapshot", new=AsyncMock(return_value=snapshot)
    ):
        response = client.post("/po/suggest-next", headers=admin_headers)

    assert response.status_code == 200
    assert response.json()["backlog"][0]["factors"] == (
        factors if include_factors else None
    )


def test_focus_feature_falls_back_when_explicit_lookup_raises():
    with (
        patch("po.get_active_focus_area", new=AsyncMock(return_value="UX")),
        patch(
            "po.get_active_focus_feature",
            new=AsyncMock(side_effect=RuntimeError("boom")),
        ),
        patch("po.match_feature", return_value="UX Designer") as match_feature,
    ):
        assert asyncio.run(_focus_feature_fail_soft()) == "UX Designer"
        match_feature.assert_called_once_with("UX")


def test_focus_feature_returns_none_when_explicit_lookup_raises_and_no_match():
    with (
        patch("po.get_active_focus_area", new=AsyncMock(return_value="UX")),
        patch(
            "po.get_active_focus_feature",
            new=AsyncMock(side_effect=RuntimeError("boom")),
        ),
        patch("po.match_feature", return_value=None) as match_feature,
    ):
        assert asyncio.run(_focus_feature_fail_soft()) is None
        match_feature.assert_called_once_with("UX")


def test_structure_compliant_stories_keeps_sub_story_and_drops_orphan():
    from po import _structure_compliant_stories

    items = [
        {
            "identifier": "SUB-1",
            "title": "Child",
            "state": "Ready",
            "parent": "MAIN",
            "priority": 2,
        },
        {
            "identifier": "ORPHAN",
            "title": "Orphan",
            "state": "Ready",
            "parent": None,
            "priority": 1,
        },
    ]
    children_by_parent = {"MAIN": [items[0]]}

    kept = _structure_compliant_stories(items, children_by_parent)

    assert [item["identifier"] for item in kept] == ["SUB-1"]
