import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import pytest

from profile_progress import build_profile_progress, compute_profile_progress

URL = "/api/v1/oracle/scope/profiles/{name}/progress"


@pytest.fixture
def board():
    def issue(n, state, *, title="Story", priority=2, **fields):
        return dict(
            identifier=f"COM-{n}",
            state=state,
            title=title,
            priority=priority,
            **fields,
        )

    return [
        issue(9, "Done", labels=["profile:vimalmenon"], parent="COM-1"),
        issue(8, "Ready", title="[completeautomate] Other work"),
        issue(7, "Blocked", parent="COM-1", blocked_by="Review copy"),
        issue(6, "Canceled", parent="COM-1"),
        issue(
            5,
            "Blocked",
            parent="COM-1",
            priority=1,
            specs={"blocked_by": ["COM-9"]},
        ),
        issue(4, "todo", parent="COM-1", title="Update Oracle"),
        issue(3, "Done", parent="COM-1", priority=1),
        issue(2, "Ready", labels=["profile:completeautomate", "split-epic"]),
        issue(1, "In Progress", labels=["profile:completeautomate", "epic"]),
        issue(
            10,
            "Done",
            title="[vimalmenon] Override",
            labels=["profile:completeautomate"],
        ),
        issue(11, "Done", feature="Oracle"),
        issue(12, "Done", labels=["profile:vimalmenon"]),
    ]


@pytest.fixture
def sources(board):
    return {
        "backlog": board,
        "specs": {
            "COM-5": {"blocked_by": ["Vendor approval"]},
            "COM-7": {"blocked_by": "Waiting on COM-4, COM-404"},
        },
        "feature_map": {
            "COM-3": "Oracle",
            "COM-5": "Oracle",
            "COM-7": "Product Owner",
        },
        "scope_changes": [
            {
                "id": "edit-1",
                "timestamp": "2026-01-01T00:00:00Z",
                "summary": "Scope edited",
            }
        ],
    }


def test_profile_counts_and_epic_coverage(sources):
    result = compute_profile_progress("completeautomate", **sources)
    assert result["summary"] == {
        "total": 7,
        "shipped": 2,
        "in_flight": 1,
        "blocked": 2,
        "coverage_pct": 28.57,
    }
    assert result["states"]["Canceled"] == 1
    assert result["states"]["Ready"] == 1
    assert result["states"]["In Review"] == 0
    epic, empty_epic = result["epics"]
    assert epic["story_ids"] == ["COM-3", "COM-5", "COM-4", "COM-6", "COM-7"]
    assert (
        epic["total_stories"],
        epic["coverage_pct"],
        empty_epic["total_stories"],
    ) == (
        5,
        20.0,
        0,
    )
    assert [bucket["feature"] for bucket in result["features"]] == [
        "Oracle",
        "Product Owner",
        "unclassified",
    ]
    other = compute_profile_progress("vimalmenon", **sources)
    assert [story["identifier"] for story in other["shipped"]] == [
        "COM-12",
        "COM-9",
    ]


def test_profile_matches_labels_and_inline_feature():
    backlog = [
        {
            "identifier": "COM-1",
            "title": "Inline feature story",
            "state": "Done",
            "feature": "Quality Assurance",
            "labels": ["profile:admin"],
        },
        {
            "identifier": "COM-2",
            "title": "Ignored story",
            "state": "Done",
            "labels": ["profile:vimalmenon"],
        },
    ]
    result = compute_profile_progress("admin", backlog)
    assert [story["identifier"] for story in result["shipped"]] == ["COM-1"]
    assert result["shipped"][0]["feature"] == "Quality Assurance"
    assert result["features"][0]["feature"] == "Quality Assurance"


def test_blocked_reasons_and_scope_changes(sources):
    result = asyncio.run(build_profile_progress("completeautomate", **sources))
    first, second = result["blocked"]
    assert first["blocked_by"] == ["Vendor approval", "COM-9"]
    assert first["blocker_states"] == {"COM-9": "Done"}
    assert second["blocked_by"] == [
        "Waiting on COM-4",
        "COM-404",
        "Review copy",
    ]
    assert second["blocker_states"] == {"COM-4": "Todo"}
    assert result["scope_changes"][0]["summary"] == "Scope edited"


@pytest.mark.parametrize("feature", ["Product Owner", "PRODUCT-OWNER", "po"])
def test_feature_filter(sources, feature):
    result = compute_profile_progress("completeautomate", feature=feature, **sources)
    assert result["feature"] == "Product Owner"
    assert result["total_stories"] == result["blocked_count"] == 1
    assert result["epics"][0]["story_ids"] == ["COM-7"]
    assert result["features"][0]["states"]["Blocked"] == 1


def test_empty_feature(sources):
    result = compute_profile_progress("completeautomate", feature="qa", **sources)
    assert result["total_stories"] == 0
    assert result["epics"] == []
    (bucket,) = result["features"]
    assert (bucket["feature"], bucket["total"], bucket["stories"]) == ("Quality Assurance", 0, [])


@pytest.mark.parametrize("failed", ["board", "specs", "features", "scope_changes"])
def test_sources_fail_independently(sources, failed):
    reads = {
        "board": ("get_backlog", sources["backlog"]),
        "specs": (
            "query_items",
            [dict(row, id=f"specs:{key}") for key, row in sources["specs"].items()],
        ),
        "features": ("list_story_features", sources["feature_map"]),
        "scope_changes": (
            "build_profile_timeline",
            {"items": sources["scope_changes"]},
        ),
    }
    mocks = {
        target: AsyncMock(
            return_value=value,
            side_effect=RuntimeError("offline") if name == failed else None,
        )
        for name, (target, value) in reads.items()
    }
    with patch.multiple("profile_progress", **mocks):
        result = asyncio.run(
            build_profile_progress("completeautomate", scope_change_limit=2)
        )
    assert result["sections"] == {name: name != failed for name in reads}
    assert result["partial"] is True
    assert result["warnings"] == [f"{failed} unavailable"]
    assert result["total_stories"] == (0 if failed == "board" else 7)
    assert bool(result["scope_changes"]) == (failed != "scope_changes")
    mocks["build_profile_timeline"].assert_awaited_once_with(
        "completeautomate", limit=2
    )
    if failed == "specs":
        assert result["blocked"][1]["blocked_by"] == ["Review copy"]
    if failed == "features":
        assert result["features"][0]["stories"][0]["identifier"] == "COM-4"


def test_fingerprint_and_order_are_stable(sources):
    first = asyncio.run(
        build_profile_progress(
            "completeautomate",
            now=datetime(2026, 1, 1, tzinfo=timezone.utc),
            **sources,
        )
    )
    sources["backlog"].reverse()
    second = asyncio.run(
        build_profile_progress(
            "completeautomate",
            now=datetime(2026, 1, 2, tzinfo=timezone.utc),
            **sources,
        )
    )
    assert first.pop("computed_at") != second.pop("computed_at")
    assert first == second
    assert [story["identifier"] for story in second["shipped"]] == [
        "COM-3",
        "COM-10",
    ]


def test_route_progress_and_empty_profile(client, admin_headers, sources):
    async def build(name, **kwargs):
        inputs = (
            sources if name == "completeautomate" else {**sources, "scope_changes": []}
        )
        return await build_profile_progress(name, **kwargs, **inputs)

    with patch("src.main.build_profile_progress", new=AsyncMock(side_effect=build)):
        response = client.get(
            URL.format(name="completeautomate"),
            params={"feature": "oracle"},
            headers=admin_headers,
        )
        empty = client.get(URL.format(name="unknown"), headers=admin_headers)
    assert response.status_code == 200
    payload = response.json()
    assert (payload["feature"], payload["total_stories"]) == ("Oracle", 3)
    assert response.headers["etag"] == 'W/"' + payload["fingerprint"] + '"'
    assert response.headers["cache-control"] == "private, max-age=60"
    assert empty.status_code == 200
    payload = empty.json()
    assert payload["total_stories"] == 0
    assert not any(
        payload[key]
        for key in (
            "shipped",
            "in_flight",
            "blocked",
            "epics",
            "features",
            "scope_changes",
        )
    )
    assert set(payload["states"].values()) == {0}


def test_malformed_sources_degrade_to_empty_sections():
    with patch(
        "profile_progress.query_items",
        new=AsyncMock(
            return_value=[
                None,
                {"id": "other"},
                {"id": "specs:COM-1", "blocked_by": ["Approval"]},
            ]
        ),
    ):
        specs = asyncio.run(
            build_profile_progress(
                "admin",
                backlog=[
                    {
                        "identifier": "COM-1",
                        "title": "Blocked story",
                        "state": "Blocked",
                        "labels": ["profile:admin"],
                        "priority": 1,
                    }
                ],
                feature_map={},
                scope_changes=[],
            )
        )
    assert specs["sections"]["specs"] is True
    assert specs["blocked"][0]["blocked_by"] == ["Approval"]

    malformed = asyncio.run(
        build_profile_progress(
            "admin",
            backlog="not-a-list",
            specs={},
            feature_map={},
            scope_changes=[],
        )
    )
    assert malformed["sections"] == {
        "board": False,
        "specs": True,
        "features": True,
        "scope_changes": True,
    }
    assert malformed["total_stories"] == 0

    mixed_rows = asyncio.run(
        build_profile_progress(
            "admin",
            backlog=["not-a-row"],
            specs={},
            feature_map={},
            scope_changes=[],
        )
    )
    assert mixed_rows["sections"]["board"] is False
    assert mixed_rows["warnings"] == ["board unavailable"]


def test_route_requires_admin(client, non_admin_headers):
    with patch("src.main.build_profile_progress", new=AsyncMock()) as build:
        response = client.get(
            URL.format(name="completeautomate"), headers=non_admin_headers
        )
    assert response.status_code == 403
    build.assert_not_awaited()
