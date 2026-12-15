import random

from po import _normalize_allocations, weighted_pick
from title_prefix import parse_profile_tag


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
        {"identifier": "COM-A", "title": "[admin] Admin story"},
        {"identifier": "COM-V", "title": "[vimalmenon] Vimal story"},
        {"identifier": "COM-C", "title": "[completeautomate] Complete story"},
    ]


def test_weighted_pick_distribution_converges():
    candidates = _tagged_candidates()
    allocations = {"admin": 20, "vimalmenon": 30, "completeautomate": 50}
    counts = {profile: 0 for profile in allocations}
    rng = random.Random(0)

    for _ in range(1000):
        picked = weighted_pick(candidates, allocations, rng)
        counts[parse_profile_tag(picked["title"])] += 1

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
        counts[parse_profile_tag(picked["title"])] += 1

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
        {"identifier": "COM-U1", "title": "Untagged one"},
        {"identifier": "COM-U2", "title": "Untagged two"},
    ]
    allocations = {"admin": 20, "vimalmenon": 30, "completeautomate": 50}
    rng = random.Random(0)
    tagged = 0
    untagged = 0

    for _ in range(1000):
        picked = weighted_pick(candidates, allocations, rng)
        if parse_profile_tag(picked["title"]):
            tagged += 1
        else:
            untagged += 1

    assert untagged > 0
    assert tagged > untagged


def test_weighted_pick_empty_or_all_untagged_returns_none():
    allocations = {"admin": 20, "vimalmenon": 30, "completeautomate": 50}

    assert weighted_pick([], allocations, random.Random(0)) is None
    assert (
        weighted_pick(
            [{"identifier": "COM-U", "title": "Untagged"}],
            allocations,
            random.Random(0),
        )
        is None
    )
