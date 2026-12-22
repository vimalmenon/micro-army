import asyncio
import logging
import random
from unittest.mock import AsyncMock, Mock, patch

import pytest
from po import DEFAULT_ALLOCATIONS, _normalize_allocations, suggest_next, weighted_pick


def test_normalize_allocations():
    defaults = {"admin": 20, "vimalmenon": 30, "completeautomate": 50}
    invalid = [
        None,
        [],
        {"admin": 20, "vimalmenon": 30, "completeautomate": "bad"},
        {"admin": True, "vimalmenon": 30, "completeautomate": 69},
        {"admin": 0, "vimalmenon": 30, "completeautomate": 70},
        {"admin": 20, "vimalmenon": 30, "completeautomate": 40},
    ]

    for allocations in invalid:
        assert _normalize_allocations(allocations) == defaults

    valid = {"admin": 20, "vimalmenon": 30, "completeautomate": 50}
    assert _normalize_allocations(valid) == valid
    assert (
        _normalize_allocations(
            {"admin": "20", "vimalmenon": "30", "completeautomate": "50"}
        )
        == valid
    )


def _tagged_candidates():
    return [
        {"identifier": "COM-A", "title": "Admin story", "labels": ["profile:admin"]},
        {
            "identifier": "COM-V",
            "title": "Vimal story",
            "labels": ["profile:vimalmenon"],
        },
        {
            "identifier": "COM-C",
            "title": "Complete story",
            "labels": ["profile:completeautomate"],
        },
    ]


def _candidate_profile(candidate):
    for label in candidate.get("labels", []):
        if label.startswith("profile:"):
            return label.split(":", 1)[1]
    return None


def test_weighted_pick_uses_profile_labels_not_title_prefixes():
    candidates = [
        {"identifier": "COM-A", "title": "Admin story", "labels": ["profile:admin"]},
        {
            "identifier": "COM-V",
            "title": "[admin] conflicting prefix",
            "labels": ["profile:vimalmenon"],
        },
    ]
    allocations = {"admin": 90, "vimalmenon": 10, "completeautomate": 5}
    rng = random.Random(7)
    counts = {"COM-A": 0, "COM-V": 0}
    for _ in range(500):
        counts[weighted_pick(candidates, allocations, rng)["identifier"]] += 1
    # If the [admin] title prefix were still read, COM-V would dominate.
    assert counts["COM-A"] > 400
    assert counts["COM-V"] < 100
    picked_neutral = weighted_pick(
        [{"identifier": "COM-P", "title": "[admin] prefix only", "labels": []}],
        allocations,
        random.Random(7),
    )
    assert picked_neutral["identifier"] == "COM-P"
    assert picked_neutral["neutral_fallback"] is True


def test_weighted_pick_returns_pick_for_label_only_candidates():
    candidates = [
        {"identifier": "COM-A", "title": "Admin story", "labels": ["profile:admin"]},
        {
            "identifier": "COM-V",
            "title": "Vimal story",
            "labels": ["profile:vimalmenon"],
        },
    ]
    allocations = {"admin": 20, "vimalmenon": 30, "completeautomate": 50}
    picked = weighted_pick(candidates, allocations, random.Random(0))
    assert picked is not None
    assert picked["identifier"] in {"COM-A", "COM-V"}


def test_weighted_pick_distribution_converges():
    candidates = _tagged_candidates()
    allocations = {"admin": 20, "vimalmenon": 30, "completeautomate": 50}
    counts = {profile: 0 for profile in allocations}
    rng = random.Random(0)

    for _ in range(1000):
        picked = weighted_pick(candidates, allocations, rng)
        counts[_candidate_profile(picked)] += 1

    assert 15 <= counts["admin"] / 10 <= 25
    assert 25 <= counts["vimalmenon"] / 10 <= 35
    assert 45 <= counts["completeautomate"] / 10 <= 55


def test_weighted_pick_allocation_shift():
    candidates = _tagged_candidates()
    allocations = {"admin": 50, "vimalmenon": 30, "completeautomate": 20}
    counts = {profile: 0 for profile in allocations}
    rng = random.Random(0)

    for _ in range(1000):
        picked = weighted_pick(candidates, allocations, rng)
        counts[_candidate_profile(picked)] += 1

    assert counts["admin"] > 400
    assert counts["completeautomate"] < 300


def test_weighted_pick_is_deterministic():
    candidates = _tagged_candidates()
    allocations = {"admin": 20, "vimalmenon": 30, "completeautomate": 50}

    first = weighted_pick(candidates, allocations, random.Random(123))
    second = weighted_pick(candidates, allocations, random.Random(123))

    assert first["identifier"] == second["identifier"]


def test_weighted_pick_neutral_candidates_do_not_starve_tagged():
    candidates = _tagged_candidates() + [
        {"identifier": "COM-U1", "title": "Untagged one", "labels": []},
        {"identifier": "COM-U2", "title": "Untagged two", "labels": []},
    ]
    allocations = {"admin": 20, "vimalmenon": 30, "completeautomate": 50}
    rng = random.Random(0)
    tagged = 0
    untagged = 0

    for _ in range(1000):
        picked = weighted_pick(candidates, allocations, rng)
        if _candidate_profile(picked):
            tagged += 1
        else:
            untagged += 1

    assert untagged == 0
    assert tagged == 1000


def test_weighted_pick_empty_returns_none_and_all_untagged_uses_last_resort():
    allocations = {"admin": 20, "vimalmenon": 30, "completeautomate": 50}

    assert weighted_pick([], allocations, random.Random(0)) is None
    picked = weighted_pick(
        [{"identifier": "COM-U", "title": "[admin] Untagged", "labels": []}],
        allocations,
        random.Random(0),
    )
    assert picked["identifier"] == "COM-U"
    assert picked["neutral_fallback"] is True
    assert picked["used_neutral_bucket"] is True
    assert picked["fallback_reason"] == "no_profile_labelled_candidates"


def _suggest(allocation_reader):
    backlog = [
        {
            "identifier": "COM-1",
            "title": "Story A",
            "state": "Ready",
            "parent": "MAIN",
            "priority": 2,
        },
        {
            "identifier": "COM-2",
            "title": "Story B",
            "state": "Ready",
            "parent": "MAIN",
            "priority": 3,
        },
    ]
    with (
        patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
        patch("po.list_story_features", new=AsyncMock(return_value={})),
        patch(
            "po.generate_text",
            new=AsyncMock(return_value="Recommend COM-2 for the next pickup."),
        ),
        patch("po.analysis_for_story", new=AsyncMock(return_value=None)),
        patch("po.get_active_focus_area", new=AsyncMock(return_value=None)),
        patch("po.get_focus", new=AsyncMock(return_value=None)),
        patch("po.oracle_focus", new=AsyncMock(return_value={})),
        patch("po.get_allocations", new=allocation_reader),
    ):
        return asyncio.run(suggest_next(rng=random.Random(0)))


@pytest.mark.parametrize("absent", [None, {}])
def test_suggest_next_absent_allocations_falls_back_to_unweighted_llm_order(absent):
    allocation_reader = AsyncMock(return_value=absent)
    with patch("po.weighted_pick", wraps=weighted_pick) as pick:
        result = _suggest(allocation_reader)

    allocation_reader.assert_awaited_once_with()
    pick.assert_called_once()
    assert pick.call_args.args[1] == DEFAULT_ALLOCATIONS
    assert [story["identifier"] for story in pick.call_args.args[0]] == [
        "COM-1",
        "COM-2",
    ]
    assert result["allocation_weighted"] is False
    assert [story["identifier"] for story in result["backlog"]] == ["COM-2", "COM-1"]
    assert all(
        story["factors"]["allocation_weight"] is None for story in result["backlog"]
    )


def test_suggest_next_allocations_read_raises_falls_back_to_unweighted(caplog):
    allocation_reader = AsyncMock(
        side_effect=RuntimeError("scope profiles unavailable")
    )
    with (
        caplog.at_level(logging.ERROR, logger="po"),
        patch("po.weighted_pick", new_callable=Mock) as pick,
    ):
        result = _suggest(allocation_reader)

    allocation_reader.assert_awaited_once_with()
    pick.assert_not_called()
    assert result["allocation_weighted"] is False
    assert [story["identifier"] for story in result["backlog"]] == ["COM-2", "COM-1"]
    assert all(
        story["factors"]["allocation_weight"] is None for story in result["backlog"]
    )
    assert "get_allocations failed, falling back to unweighted selection" in caplog.text
    assert "scope profiles unavailable" in caplog.text


def test_suggest_next_unpickable_story_never_returned_even_with_highest_weight():
    """Exclude blocked stories before applying profile weights."""
    backlog = [
        {
            "identifier": "COM-1",
            "title": "[admin] Blocked admin story",
            "state": "Blocked",
            "parent": "MAIN",
            "priority": 1,
        },
        {
            "identifier": "COM-2",
            "title": "[admin] Ready admin story",
            "state": "Ready",
            "parent": "MAIN",
            "priority": 2,
        },
        {
            "identifier": "COM-3",
            "title": "[vimalmenon] Ready story",
            "state": "Ready",
            "parent": "MAIN",
            "priority": 3,
        },
    ]
    allocation_reader = AsyncMock(
        return_value={"admin": 90, "vimalmenon": 5, "completeautomate": 5}
    )
    with (
        patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
        patch("po.list_story_features", new=AsyncMock(return_value={})),
        patch(
            "po.generate_text",
            new=AsyncMock(return_value="Recommend COM-2 for the next pickup."),
        ),
        patch("po.analysis_for_story", new=AsyncMock(return_value=None)),
        patch("po.get_active_focus_area", new=AsyncMock(return_value=None)),
        patch("po.get_focus", new=AsyncMock(return_value=None)),
        patch("po.oracle_focus", new=AsyncMock(return_value={})),
        patch("po.get_allocations", new=allocation_reader),
        patch("po.weighted_pick", wraps=weighted_pick) as pick,
    ):
        result = asyncio.run(suggest_next(rng=random.Random(0)))

    pick.assert_called_once()
    assert {story["identifier"] for story in pick.call_args.args[0]} == {
        "COM-2",
        "COM-3",
    }
    assert "COM-1" not in {story["identifier"] for story in result["backlog"]}


def test_suggest_next_weighted_pick_cannot_promote_feature_over_ux():
    """Apply profile weights only to UX stories when one is pickable."""
    from po import _is_ux_story

    backlog = [
        {
            "identifier": "COM-1",
            "title": "UX: Fix mobile header",
            "state": "Ready",
            "parent": "MAIN",
            "priority": 2,
        },
        {
            "identifier": "COM-2",
            "title": "[admin] Feature story",
            "state": "Ready",
            "parent": "MAIN",
            "priority": 1,
        },
    ]
    allocation_reader = AsyncMock(
        return_value={"admin": 90, "vimalmenon": 5, "completeautomate": 5}
    )
    with (
        patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
        patch("po.list_story_features", new=AsyncMock(return_value={})),
        patch(
            "po.generate_text",
            new=AsyncMock(return_value="Recommend COM-2 for the next pickup."),
        ),
        patch("po.analysis_for_story", new=AsyncMock(return_value=None)),
        patch("po.get_active_focus_area", new=AsyncMock(return_value=None)),
        patch("po.get_focus", new=AsyncMock(return_value=None)),
        patch("po.oracle_focus", new=AsyncMock(return_value={})),
        patch("po.get_allocations", new=allocation_reader),
        patch("po.weighted_pick", wraps=weighted_pick) as pick,
    ):
        result = asyncio.run(suggest_next(rng=random.Random(0)))

    pick.assert_called_once()
    candidates = pick.call_args.args[0]
    assert candidates and all(_is_ux_story(story, {}) for story in candidates)
    assert "COM-2" not in {story["identifier"] for story in candidates}
    assert result["backlog"][0]["identifier"] == "COM-1"


def test_suggest_next_weights_label_only_candidates_without_false_fallback():
    backlog = [
        {
            "identifier": "COM-1",
            "title": "Story A",
            "labels": ["profile:vimalmenon"],
            "state": "Ready",
            "parent": "MAIN",
            "priority": 2,
        },
        {
            "identifier": "COM-2",
            "title": "Story B",
            "labels": ["profile:admin"],
            "state": "Ready",
            "parent": "MAIN",
            "priority": 3,
        },
    ]
    allocations = {"admin": 90, "vimalmenon": 8, "completeautomate": 2}
    with (
        patch("po.get_backlog", new=AsyncMock(return_value=backlog)),
        patch("po.list_story_features", new=AsyncMock(return_value={})),
        patch(
            "po.generate_text",
            new=AsyncMock(return_value="Recommend COM-1 for the next pickup."),
        ),
        patch("po.analysis_for_story", new=AsyncMock(return_value=None)),
        patch("po.get_active_focus_area", new=AsyncMock(return_value=None)),
        patch("po.get_active_focus_feature", new=AsyncMock(return_value=None)),
        patch("po.get_focus", new=AsyncMock(return_value=None)),
        patch("po.oracle_focus", new=AsyncMock(return_value={})),
        patch("po.get_allocations", new=AsyncMock(return_value=allocations)),
        patch("po.record_profile_usage", new=AsyncMock()),
    ):
        result = asyncio.run(suggest_next(rng=random.Random(0)))

    assert result["allocation_weighted"] is True
    assert result["backlog"][0]["identifier"] == "COM-2"
    assert result["backlog"][0]["factors"]["profile"] == "admin"
    assert result["backlog"][0]["factors"]["allocation_weight"] == 90
    assert result["backlog"][1]["factors"]["profile"] == "vimalmenon"
