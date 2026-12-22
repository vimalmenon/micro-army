import asyncio
import random
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import po
from scope_allocation import choose_creation_profile, select_creation_profile

ALLOCATIONS = {"admin": 20, "vimalmenon": 30, "completeautomate": 50}
NOW = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)


def _story(identifier, profile=None, state="Todo"):
    return {
        "identifier": identifier,
        "title": f"story {identifier}",
        "labels": [f"profile:{profile}"] if profile else [],
        "state": state,
        "created_at": NOW.isoformat(),
    }


def test_next_created_story_targets_furthest_profile_below_target():
    # admin 0/20, vimalmenon 0/30, completeautomate 0/50: completeautomate is
    # furthest below its target and gets the next created unit.
    backlog = [_story("COM-1")]  # neutral story -> all profile actuals are 0%
    choice = select_creation_profile(backlog, ALLOCATIONS, now=NOW)

    assert choice["profile"] == "completeautomate"
    assert choice["source"] == "quota_deficit"
    assert choice["deficit_pct"] == 50.0
    assert choice["actual_pct"] == 0.0
    assert choice["target_pct"] == 50
    assert "furthest below target" in choice["reason"]
    assert "completeautomate" in choice["reason"]
    by_name = {p["name"]: p for p in choice["quota"]["profiles"]}
    assert by_name["admin"]["actual_pct"] == 0.0
    assert by_name["admin"]["target_pct"] == 20
    assert by_name["completeautomate"]["actual_pct"] == 0.0
    assert by_name["completeautomate"]["target_pct"] == 50


def test_sequential_labels_keep_distributing_to_under_target_profiles():
    backlog = [_story("COM-1")]
    first = select_creation_profile(backlog, ALLOCATIONS, now=NOW)
    second = select_creation_profile(
        backlog, ALLOCATIONS, now=NOW, extra_profiles=[first["profile"]]
    )
    assert first["profile"] == "completeautomate"
    # After one completeautomate story the window is 1 story (100% complete),
    # so vimalmenon (30pp below) is now furthest below target.
    assert second["profile"] == "vimalmenon"


def test_tolerance_band_de_prioritises_over_target_without_blocking():
    # Actuals: admin 12.5% (7.5pp below target 20, inside ±10 band),
    # vimalmenon 25% (5pp below target 30, inside band),
    # completeautomate 62.5% (12.5pp over target 50, outside band).
    backlog = [
        _story("COM-1", "admin"),
        _story("COM-2", "vimalmenon"),
        _story("COM-3", "vimalmenon"),
        *[_story(f"COM-{i}", "completeautomate") for i in range(4, 9)],
    ]
    counts = {"admin": 0, "vimalmenon": 0, "completeautomate": 0}
    rng = random.Random(42)
    for _ in range(1500):
        choice = choose_creation_profile(
            select_creation_profile(backlog, ALLOCATIONS, now=NOW)["quota"],
            ALLOCATIONS,
            rng=rng,
        )
        assert choice["source"] == "allocation_weights"
        assert choice["satisfied"] is True
        assert "tolerance" in choice["reason"] or "de-prioritised" in choice["reason"]
        counts[choice["profile"]] += 1

    # Over-target completeautomate is de-prioritised (weight 1 vs 20/30), not blocked.
    assert 0 < counts["completeautomate"] < 80
    assert counts["admin"] > counts["completeautomate"] * 3
    assert counts["vimalmenon"] > counts["completeautomate"] * 3


def test_tolerance_band_does_not_hide_large_deficit():
    # admin 0/20 deficit 20pp > 10pp tolerance -> admin gets next creation,
    # even though completeautomate is currently on target (50/50).
    backlog = [
        *[_story(f"COM-V{i}", "vimalmenon") for i in range(3)],
        *[_story(f"COM-C{i}", "completeautomate") for i in range(5)],
    ]
    choice = select_creation_profile(backlog, ALLOCATIONS, now=NOW)
    assert choice["profile"] == "admin"
    assert choice["source"] == "quota_deficit"
    assert choice["deficit_pct"] == 20.0


def test_after_window_satisfied_creation_follows_allocation_weights():
    backlog = [
        *[_story(f"COM-A{i}", "admin") for i in range(2)],
        *[_story(f"COM-V{i}", "vimalmenon") for i in range(3)],
        *[_story(f"COM-C{i}", "completeautomate") for i in range(5)],
    ]
    quota = select_creation_profile(backlog, ALLOCATIONS, now=NOW)["quota"]
    counts = {"admin": 0, "vimalmenon": 0, "completeautomate": 0}
    rng = random.Random(7)
    for _ in range(2000):
        choice = choose_creation_profile(quota, ALLOCATIONS, rng=rng)
        assert choice["source"] == "allocation_weights"
        counts[choice["profile"]] += 1

    assert 300 <= counts["admin"] <= 500
    assert 500 <= counts["vimalmenon"] <= 700
    assert 900 <= counts["completeautomate"] <= 1100


def test_weighted_pick_side_uses_same_allocations_for_satisfied_window():
    candidates = [
        {"identifier": "COM-A", "title": "A", "labels": ["profile:admin"]},
        {"identifier": "COM-V", "title": "V", "labels": ["profile:vimalmenon"]},
        {"identifier": "COM-C", "title": "C", "labels": ["profile:completeautomate"]},
    ]
    counts = {"admin": 0, "vimalmenon": 0, "completeautomate": 0}
    rng = random.Random(11)
    for _ in range(1000):
        picked = po.weighted_pick(candidates, ALLOCATIONS, rng)
        profile = picked["labels"][0].split(":", 1)[1]
        counts[profile] += 1
    assert 15 <= counts["admin"] / 10 <= 25
    assert 25 <= counts["vimalmenon"] / 10 <= 35
    assert 45 <= counts["completeautomate"] / 10 <= 55


def test_both_creation_and_pick_read_the_same_allocation_source():
    allocations = {"admin": 70, "vimalmenon": 20, "completeautomate": 10}
    backlog = [_story("COM-1")]
    created = {"identifier": "COM-90", "url": None}
    with (
        patch("po.get_allocations", new=AsyncMock(return_value=allocations)) as read,
        patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
        patch("po.review_and_refine_story", new=AsyncMock(return_value={})),
        patch("po.create_issue", new=AsyncMock(return_value=created)) as create,
        patch("po.classify_story_on_create", new=AsyncMock()),
        patch("po._audit", new=AsyncMock()),
    ):
        result = asyncio.run(po.create_story("Work"))
        read.assert_awaited_once_with()
        assert create.await_args.args[4] == ["profile:admin"]
        assert result["profile"] == "admin"
        assert result["profile_choice"]["allocations"] == allocations

    # PO pick side receives the exact same allocation map from get_allocations.
    picked = po.weighted_pick(
        [
            {"identifier": "COM-A", "labels": ["profile:admin"]},
            {"identifier": "COM-C", "labels": ["profile:completeautomate"]},
        ],
        result["profile_choice"]["allocations"],
        random.Random(3),
    )
    assert picked is not None
    assert picked["identifier"] == "COM-A"


def test_create_story_response_records_choice_and_reason():
    created = {"identifier": "COM-91", "url": "https://example/COM-91"}
    with (
        patch("po.get_allocations", new=AsyncMock(return_value=ALLOCATIONS)),
        patch("po.get_backlog", new=AsyncMock(return_value=[_story("COM-1")])),
        patch("po.review_and_refine_story", new=AsyncMock(return_value={})),
        patch("po.create_issue", new=AsyncMock(return_value=created)) as create,
        patch("po.classify_story_on_create", new=AsyncMock()),
        patch("po._audit", new=AsyncMock()),
    ):
        result = asyncio.run(po.create_story("Unmapped work"))
    assert create.await_args.args[4] == ["profile:completeautomate"]
    assert result["profile"] == "completeautomate"
    choice = result["profile_choice"]
    assert choice["source"] == "quota_deficit"
    assert choice["window_days"] == 30
    assert choice["tolerance_pct"] == 10
    assert choice["quota"]["total_stories"] == 1
    assert "furthest below target" in choice["reason"]
