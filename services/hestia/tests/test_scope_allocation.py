from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from athena_client import UpstreamError
from scope_allocation import compute_quota
from scope_profiles import ALLOCATION_NAMES

NOW = datetime(2026, 12, 15, tzinfo=timezone.utc)
ALLOCATIONS = {"admin": 20, "vimalmenon": 30, "completeautomate": 50}


def story(identifier, title="[admin] story", state="Todo", created_at=None, **extra):
    return {
        "identifier": identifier,
        "title": title,
        "state": state,
        "created_at": NOW.isoformat() if created_at is None else created_at,
        **extra,
    }


def profile(result, name):
    return next(item for item in result["profiles"] if item["name"] == name)


def test_aggregation_and_untagged_remainder():
    result = compute_quota(
        [
            story("COM-1", "[admin] one"),
            story("COM-2", "[vimalmenon] two"),
            story("COM-3", "[completeautomate] three"),
            story("COM-4", "untagged"),
        ],
        ALLOCATIONS,
        now=NOW,
    )

    assert result["total_stories"] == 4
    assert result["untagged_count"] == 1
    assert result["untagged_pct"] == 25.0
    assert sum(item["actual_count"] for item in result["profiles"]) + 1 == 4
    assert profile(result, "admin") == {
        "name": "admin",
        "target_pct": 20,
        "actual_pct": 25.0,
        "actual_count": 1,
        "delta_pct": 5.0,
        "on_target": True,
        "within_tolerance": True,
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
        story("COM-1", "[admin] child", parent="EPIC-1"),
        story("COM-2", "[vimalmenon] leaf"),
        *[
            story(f"COM-{index}", state=state)
            for index, state in enumerate(
                ["Done", "Canceled", "Archived", "Duplicate", "Pending", "Ready"],
                start=3,
            )
        ],
        *[
            story(f"COM-{index}", title=f"[completeautomate] {state}", state=state)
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


def test_title_prefix_tagging_only():
    result = compute_quota(
        [
            story("COM-1", "[admin] x"),
            story("COM-2", "[vimalmenon] y"),
            story("COM-3", "[completeautomate] z"),
            story("COM-4", "[ADMIN] no"),
            story("COM-5", "prefix [admin] no"),
        ],
        ALLOCATIONS,
        now=NOW,
    )
    assert [profile(result, name)["actual_count"] for name in ALLOCATION_NAMES] == [
        1,
        1,
        1,
    ]
    assert result["untagged_count"] == 2


@pytest.mark.parametrize(
    ("count", "target", "expected"),
    [(1, 90, True), (1, 110, True), (1, 89, False), (1, 111, False)],
)
def test_tolerance_boundary(count, target, expected):
    result = compute_quota(
        [story(f"COM-{index}") for index in range(count)],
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
        [story(f"COM-{index}") for index in range(count)],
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
        story(f"COM-{index}", f"[{tag}] story", created_at=created_at)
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
