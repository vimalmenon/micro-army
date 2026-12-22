from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from athena_client import UpstreamError
from scope_allocation import compute_quota

NOW = datetime(2026, 12, 15, tzinfo=timezone.utc)
ALLOCATIONS = {"admin": 20, "vimalmenon": 30, "completeautomate": 50}


def story(identifier, title="untagged story", state="Todo", created_at=None, **extra):
    return {
        "identifier": identifier,
        "title": title,
        "labels": [],
        "state": state,
        "created_at": NOW.isoformat() if created_at is None else created_at,
        **extra,
    }


def profile(result, name):
    return next(item for item in result["profiles"] if item["name"] == name)


def test_aggregation_and_untagged_remainder():
    result = compute_quota(
        [
            story("COM-1", "one", labels=["profile:admin"]),
            story("COM-2", "two", labels=["profile:vimalmenon"]),
            story("COM-3", "three", labels=["profile:completeautomate"]),
            story("COM-4", "untagged"),
        ],
        ALLOCATIONS,
        now=NOW,
    )

    assert result["total_stories"] == 4
    assert result["profile_total"] == 3
    assert result["neutral_count"] == 1
    assert result["neutral_pct"] == 25.0
    assert result["untagged_count"] == 1
    assert result["untagged_pct"] == 25.0
    assert sum(item["actual_count"] for item in result["profiles"]) + 1 == 4
    assert profile(result, "admin") == {
        "name": "admin",
        "target_pct": 20,
        "actual_pct": 33.3,
        "actual_count": 1,
        "delta_pct": 13.3,
        "on_target": False,
        "within_tolerance": False,
    }


def test_cutoff_is_inclusive_and_invalid_dates_are_excluded():
    boundary = (NOW - timedelta(days=30)).isoformat()
    older = (NOW - timedelta(days=30, seconds=1)).isoformat()
    missing = story("COM-4")
    missing.pop("created_at")
    result = compute_quota(
        [
            story("COM-1", created_at=boundary),
            story("COM-2", created_at=older),
            story("COM-3", created_at="not-a-date"),
            missing,
        ],
        ALLOCATIONS,
        now=NOW,
    )
    assert result["total_stories"] == 1


def test_state_filter_and_epic_exclusion():
    backlog = [
        story("EPIC-1", created_at=NOW.isoformat()),
        story("COM-1", "child", parent="EPIC-1", labels=["profile:admin"]),
        story("COM-2", "leaf", labels=["profile:vimalmenon"]),
        *[
            story(
                f"COM-{index}",
                state=state,
                labels=["profile:admin"] if state == "Ready" else [],
            )
            for index, state in enumerate(
                ["Done", "Canceled", "Archived", "Duplicate", "Pending", "Ready"],
                start=3,
            )
        ],
        *[
            story(f"COM-{index}", state=state, labels=["profile:completeautomate"])
            for index, state in enumerate(
                ["Todo", "Backlog", "In Progress", "Blocked"], start=10
            )
        ],
    ]
    result = compute_quota(backlog, ALLOCATIONS, now=NOW)
    assert result["total_stories"] == 6
    assert profile(result, "admin")["actual_count"] == 1
    assert profile(result, "vimalmenon")["actual_count"] == 1
    assert profile(result, "completeautomate")["actual_count"] == 4


def test_profile_label_is_canonical_and_title_prefix_is_retired():
    result = compute_quota(
        [
            story("COM-1", "labelled, no prefix", labels=["profile:admin"]),
            story("COM-2", "[vimalmenon] prefix only"),
            story("COM-3", "[completeautomate] prefix only too"),
            story("COM-4", "no label or prefix"),
            story("COM-5", "label wins over prefix", labels=["profile:admin"]),
            story(
                "COM-6",
                "[admin] conflicting prefix but vimalmenon label",
                labels=["profile:vimalmenon"],
            ),
        ],
        ALLOCATIONS,
        now=NOW,
    )

    assert result["total_stories"] == 6
    admin = profile(result, "admin")
    assert admin["actual_count"] == 2
    assert admin["actual_pct"] == round(2 * 100 / 3, 1)
    assert profile(result, "vimalmenon")["actual_count"] == 1
    assert profile(result, "completeautomate")["actual_count"] == 0
    assert result["neutral_count"] == 3
    assert result["neutral_pct"] == 50.0
    assert result["untagged_count"] == 3
    assert result["untagged_pct"] == 50.0


def test_neutral_story_without_label_or_prefix_and_website_fallback():
    result = compute_quota(
        [
            story("COM-1", "neutral"),
            story("COM-2", "site work", labels=["vimalmenon.com"]),
            story(
                "COM-3",
                "profile label beats website label",
                labels=["profile:admin", "vimalmenon.com"],
            ),
        ],
        ALLOCATIONS,
        now=NOW,
    )
    assert profile(result, "admin")["actual_count"] == 1
    assert profile(result, "vimalmenon")["actual_count"] == 0
    assert profile(result, "completeautomate")["actual_count"] == 0
    assert result["profile_total"] == 1
    assert result["neutral_count"] == 2
    assert result["untagged_count"] == 2


def test_quota_actual_pct_moves_when_labelled_story_is_created():
    before = compute_quota(
        [story("COM-1", "neutral existing story")],
        ALLOCATIONS,
        now=NOW,
    )
    after = compute_quota(
        [
            story("COM-1", "neutral existing story"),
            story("COM-2", "labelled admin story", labels=["profile:admin"]),
        ],
        ALLOCATIONS,
        now=NOW,
    )

    assert profile(before, "admin")["actual_count"] == 0
    assert profile(before, "admin")["actual_pct"] == 0.0
    assert profile(after, "admin")["actual_count"] == 1
    assert profile(after, "admin")["actual_pct"] == 100.0
    assert (
        profile(after, "admin")["actual_pct"] != profile(before, "admin")["actual_pct"]
    )
    assert result_untagged(after) == 1
    assert result_untagged(before) == 1


def result_untagged(result):
    return result["untagged_count"]


@pytest.mark.parametrize(
    ("count", "target", "expected"),
    [(1, 90, True), (1, 110, True), (1, 89, False), (1, 111, False)],
)
def test_tolerance_boundary(count, target, expected):
    result = compute_quota(
        [story(f"COM-{index}", labels=["profile:admin"]) for index in range(count)],
        {"admin": target},
        now=NOW,
    )
    assert profile(result, "admin")["on_target"] is expected


@pytest.mark.parametrize(
    ("count", "target", "expected"),
    [(1, 90, True), (1, 110, True), (1, 89, False), (1, 111, False), (1, 100, True)],
)
def test_within_tolerance_flag(count, target, expected):
    result = compute_quota(
        [story(f"COM-{index}", labels=["profile:admin"]) for index in range(count)],
        {"admin": target},
        now=NOW,
    )
    assert profile(result, "admin")["within_tolerance"] is expected


def test_zero_qualifying_stories():
    result = compute_quota(
        [story("COM-1", state="Done")],
        ALLOCATIONS,
        now=NOW,
    )
    assert result["total_stories"] == 0
    assert result["untagged_count"] == 0
    assert all(item["actual_pct"] == 0.0 for item in result["profiles"])
    assert all(item["actual_count"] == 0 for item in result["profiles"])


@pytest.mark.parametrize(
    ("tags", "actual_pct", "delta_pct", "within_tolerance"),
    [
        (
            ["admin"] * 2 + ["vimalmenon"] * 3 + ["completeautomate"] * 5,
            20.0,
            0.0,
            True,
        ),
        (["admin"], 100.0, 80.0, False),
    ],
)
def test_quota_route(
    client, admin_headers, tags, actual_pct, delta_pct, within_tolerance
):
    created_at = datetime.now(timezone.utc).isoformat()
    backlog = [
        story(
            f"COM-{index}",
            f"story {index}",
            created_at=created_at,
            labels=[f"profile:{tag}"],
        )
        for index, tag in enumerate(tags, start=1)
    ]
    with patch("src.main.get_backlog", new=AsyncMock(return_value=backlog)), patch(
        "src.main.get_allocations", new=AsyncMock(return_value=ALLOCATIONS)
    ):
        response = client.get(
            "/api/v1/oracle/scope/profiles/quota", headers=admin_headers
        )
    assert response.status_code == 200
    result = response.json()
    assert result["total_stories"] == len(tags)
    for item in result["profiles"]:
        assert {
            "target_pct",
            "actual_pct",
            "delta_pct",
            "within_tolerance",
        } <= item.keys()
        assert isinstance(item["within_tolerance"], bool)
    admin = profile(result, "admin")
    assert admin["actual_count"] == tags.count("admin")
    assert admin["target_pct"] == 20
    assert admin["actual_pct"] == actual_pct
    assert admin["delta_pct"] == delta_pct
    assert admin["within_tolerance"] is within_tolerance


def test_quota_route_returns_bad_gateway_for_upstream_error(client, admin_headers):
    with patch(
        "src.main.get_backlog",
        new=AsyncMock(side_effect=UpstreamError("linear unavailable")),
    ), patch("src.main.get_allocations", new=AsyncMock(return_value=ALLOCATIONS)):
        response = client.get(
            "/api/v1/oracle/scope/profiles/quota", headers=admin_headers
        )
    assert response.status_code == 502


def test_untagged_stories_do_not_move_any_profile_actual_pct():
    labelled = [
        story("COM-1", "one", labels=["profile:admin"]),
        story("COM-2", "two", labels=["profile:vimalmenon"]),
        story("COM-3", "three", labels=["profile:completeautomate"]),
    ]
    with_untagged = labelled + [
        story(f"COM-{index}", "neutral") for index in range(10, 15)
    ]
    before = compute_quota(labelled, ALLOCATIONS, now=NOW)
    after = compute_quota(with_untagged, ALLOCATIONS, now=NOW)
    for name in ALLOCATIONS:
        assert (
            profile(after, name)["actual_count"]
            == profile(before, name)["actual_count"]
        )
        assert profile(after, name)["actual_pct"] == profile(before, name)["actual_pct"]
        assert profile(after, name)["delta_pct"] == profile(before, name)["delta_pct"]
    assert before["neutral_count"] == 0
    assert after["neutral_count"] == 5
    assert after["profile_total"] == 3
    assert after["neutral_pct"] == round(5 * 100 / 8, 1)


def test_only_untagged_stories_report_zero_actuals_without_error():
    result = compute_quota([story("COM-1"), story("COM-2")], ALLOCATIONS, now=NOW)
    assert result["profile_total"] == 0
    assert result["neutral_count"] == 2
    assert result["neutral_pct"] == 100.0
    for name in ALLOCATIONS:
        assert profile(result, name)["actual_count"] == 0
        assert profile(result, name)["actual_pct"] == 0.0
