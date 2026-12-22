"""Tests for Oracle scope profile catalog-reference health checks."""

import asyncio
from unittest.mock import AsyncMock, patch

import focus_areas
import oracle_parameters
import pytest
import scope_profiles
from clio_client import UpstreamError
from scope_profile_health import build_profile_health, run_profile_health_check

FOCUS_STATE = {
    "focuses": ["Admin PWA", "Growth"],
    "active": "Growth",
    "features": {"Admin PWA": None, "Growth": "Oracle"},
}
ROUTES = {
    "/seo",
    "/oracle",
    "GET /api/v1/oracle/guidelines",
    "/api/v1/oracle/guidelines",
}
PARAMETERS = {"scope_text", "in_scope", "out_of_scope", "risk_appetite"}


def _profile(entries_in, entries_out=None, **extra):
    return {
        "name": "admin",
        "label": "Admin",
        "in_scope": entries_in,
        "out_of_scope": entries_out or [],
        **extra,
    }


def test_build_profile_health_valid_references_are_healthy():
    result = build_profile_health(
        [
            _profile(
                [
                    "focus:Admin PWA",
                    "focus:growth",
                    "route:/seo",
                    "/oracle",
                    "route:GET /api/v1/oracle/guidelines",
                    "param:risk_appetite",
                    "plain scope entry",
                    "other:value",
                ]
            )
        ],
        FOCUS_STATE,
        ROUTES,
        PARAMETERS,
    )

    assert result["total_warnings"] == 0
    assert result["profiles"] == [
        {"name": "admin", "label": "Admin", "healthy": True, "warnings": []}
    ]


def test_build_profile_health_flags_deleted_focus_retired_route_and_inactive_parameter():
    result = build_profile_health(
        [
            _profile(
                ["focus:Deleted Focus", "route:/retired", "param:removed_key"],
                ["/stories/old"],
            )
        ],
        FOCUS_STATE,
        ROUTES,
        PARAMETERS,
    )

    warnings = result["profiles"][0]["warnings"]
    assert result["total_warnings"] == 4
    assert result["profiles"][0]["healthy"] is False
    assert [warning["kind"] for warning in warnings] == [
        "orphaned_focus_area",
        "retired_route",
        "inactive_parameter",
        "retired_route",
    ]
    assert warnings[0]["reference"] == "focus:Deleted Focus"
    assert warnings[0]["field"] == "in_scope"
    assert "no longer exists" in warnings[0]["message"]
    assert warnings[1]["reference"] == "route:/retired"
    assert "retired or unreachable" in warnings[1]["message"]
    assert warnings[2]["reference"] == "param:removed_key"
    assert "inactive" in warnings[2]["message"]
    assert warnings[3]["reference"] == "/stories/old"
    assert warnings[3]["field"] == "out_of_scope"


def test_build_profile_health_flags_focus_mapped_to_retired_feature():
    result = build_profile_health(
        [_profile(["focus:Growth"])],
        {
            "focuses": ["Growth"],
            "active": None,
            "features": {"Growth": "Retired Feature"},
        },
        ROUTES,
        PARAMETERS,
    )

    warning = result["profiles"][0]["warnings"][0]
    assert warning["kind"] == "orphaned_focus_area"
    assert "retired feature" in warning["message"]
    assert "Retired Feature" in warning["message"]


def test_build_profile_health_unmapped_focus_is_not_orphaned():
    result = build_profile_health(
        [_profile(["focus:Growth"])],
        {"focuses": ["Growth"], "active": "Growth", "features": {"Growth": None}},
        ROUTES,
        PARAMETERS,
    )

    assert result["total_warnings"] == 0


def test_build_profile_health_resolves_own_or_fallback_catalog_per_profile():
    result = build_profile_health(
        [
            _profile(["focus:Admin PWA"]),
            _profile(["focus:Admin PWA", "focus:Growth"], name="completeautomate"),
            _profile(["focus:Growth"], name="vimalmenon"),
        ],
        {
            "focuses": ["Growth"],
            "features": {"Growth": "Oracle"},
            "profiles": {
                "admin": {
                    "focuses": ["Admin PWA"],
                    "features": {"Admin PWA": "Oracle"},
                },
                "completeautomate": {
                    "focuses": ["Growth"],
                    "features": {"Growth": "Retired Feature"},
                },
                "vimalmenon": {"focuses": []},
            },
        },
        ROUTES,
        PARAMETERS,
    )
    admin, completeautomate, vimalmenon = result["profiles"]
    assert admin["healthy"] is True
    assert vimalmenon["healthy"] is True
    assert result["total_warnings"] == 2
    missing, retired = completeautomate["warnings"]
    assert missing["reference"] == "focus:Admin PWA"
    assert "no longer exists" in missing["message"]
    assert retired["reference"] == "focus:Growth"
    assert "retired feature" in retired["message"]


def test_build_profile_health_deduplicates_within_field_but_not_across_fields():
    result = build_profile_health(
        [_profile(["route:/old", "route:/old"], ["route:/old"])],
        FOCUS_STATE,
        ROUTES,
        PARAMETERS,
    )

    warnings = result["profiles"][0]["warnings"]
    assert [(warning["field"], warning["reference"]) for warning in warnings] == [
        ("in_scope", "route:/old"),
        ("out_of_scope", "route:/old"),
    ]


def test_build_profile_health_skips_unavailable_catalogs():
    profile = _profile(
        ["focus:Deleted", "route:/retired", "param:removed"],
        ["focus:AlsoDeleted"],
    )

    result = build_profile_health([profile], None, ROUTES, None)

    warnings = result["profiles"][0]["warnings"]
    assert [(warning["kind"], warning["field"]) for warning in warnings] == [
        ("retired_route", "in_scope")
    ]

    result_with_params = build_profile_health(
        [profile], FOCUS_STATE, ROUTES, PARAMETERS
    )
    assert [
        warning["kind"] for warning in result_with_params["profiles"][0]["warnings"]
    ] == [
        "orphaned_focus_area",
        "retired_route",
        "inactive_parameter",
        "orphaned_focus_area",
    ]


def test_build_profile_health_ignores_malformed_entries_and_profiles():
    result = build_profile_health(
        [
            "not-a-profile",
            {"name": "missing-lists", "in_scope": "focus:Deleted"},
            {"name": 123, "in_scope": ["focus:Deleted"]},
            {
                "name": "mixed",
                "in_scope": [None, 4, "  ", "focus:Admin PWA"],
                "out_of_scope": None,
            },
        ],
        FOCUS_STATE,
        ROUTES,
        PARAMETERS,
    )

    assert result["profiles"] == [
        {
            "name": "missing-lists",
            "label": "missing-lists",
            "healthy": True,
            "warnings": [],
        },
        {"name": "mixed", "label": "mixed", "healthy": True, "warnings": []},
    ]
    assert result["total_warnings"] == 0


def test_run_profile_health_check_uses_strict_loaders_and_returns_findings():
    profile = _profile(["focus:Deleted", "route:/seo", "param:removed"])
    list_profiles = AsyncMock(return_value=[profile])
    list_focus = AsyncMock(return_value=FOCUS_STATE)
    get_parameters = AsyncMock(return_value=[{"key": "risk_appetite"}])

    with (
        patch("scope_profile_health.scope_profiles.list_profiles", new=list_profiles),
        patch("scope_profile_health.focus_areas.list_all_focus_states", new=list_focus),
        patch(
            "scope_profile_health.oracle_parameters.get_parameters",
            new=get_parameters,
        ),
    ):
        result = asyncio.run(run_profile_health_check())

    list_profiles.assert_awaited_once_with(strict=True)
    list_focus.assert_awaited_once_with(strict=True)
    get_parameters.assert_awaited_once_with(strict=True)
    assert result["error"] is None
    assert result["total_warnings"] == 2
    assert [warning["kind"] for warning in result["profiles"][0]["warnings"]] == [
        "orphaned_focus_area",
        "inactive_parameter",
    ]
    assert isinstance(result["checked_at"], str)


def test_run_profile_health_check_profile_failure_fails_soft():
    with patch(
        "scope_profile_health.scope_profiles.list_profiles",
        new=AsyncMock(side_effect=RuntimeError("profiles down")),
    ):
        result = asyncio.run(run_profile_health_check())

    assert result["profiles"] == []
    assert result["total_warnings"] == 0
    assert result["error"] == "profiles down"
    assert result["checked_at"]


def test_run_profile_health_check_skips_catalogs_that_fail():
    profile = _profile(["focus:Deleted", "route:/seo", "param:removed"])
    with (
        patch(
            "scope_profile_health.scope_profiles.list_profiles",
            new=AsyncMock(return_value=[profile]),
        ),
        patch(
            "scope_profile_health.focus_areas.list_all_focus_states",
            new=AsyncMock(side_effect=RuntimeError("focus down")),
        ),
        patch(
            "scope_profile_health.oracle_parameters.get_parameters",
            new=AsyncMock(side_effect=RuntimeError("params down")),
        ),
    ):
        result = asyncio.run(run_profile_health_check())

    assert result["error"] is None
    assert result["total_warnings"] == 0
    assert result["profiles"][0]["healthy"] is True


def test_health_endpoint_returns_health_payload(client, admin_headers):
    payload = {
        "profiles": [
            {
                "name": "admin",
                "label": "Admin",
                "healthy": False,
                "warnings": [
                    {
                        "kind": "retired_route",
                        "reference": "route:/old",
                        "field": "in_scope",
                        "message": "Profile 'admin': route '/old' is retired or unreachable.",
                    }
                ],
            }
        ],
        "total_warnings": 1,
        "checked_at": "2026-12-21T00:00:00+00:00",
        "error": None,
    }
    with patch(
        "src.main.run_profile_health_check", new=AsyncMock(return_value=payload)
    ):
        response = client.get(
            "/api/v1/oracle/scope/profiles/health", headers=admin_headers
        )

    assert response.status_code == 200
    assert response.json() == payload


def test_strict_loaders_propagate_upstream_failures():
    with patch(
        "focus_areas.get_item_strict",
        new=AsyncMock(side_effect=UpstreamError("clio down")),
    ):
        with pytest.raises(UpstreamError, match="clio down"):
            asyncio.run(focus_areas.list_focus_areas(strict=True))

    with patch(
        "scope_profiles.get_item_strict",
        new=AsyncMock(side_effect=UpstreamError("clio down")),
    ):
        with pytest.raises(UpstreamError, match="clio down"):
            asyncio.run(scope_profiles.list_profiles(strict=True))

    scope = {
        "scope_text": "Scope",
        "in_scope": ["platform"],
        "out_of_scope": ["finance"],
        "updated_at": None,
        "updated_by": "admin",
    }
    with (
        patch(
            "oracle_parameters.get_scope",
            new=AsyncMock(return_value=scope),
        ),
        patch(
            "oracle_parameters.query_items",
            new=AsyncMock(side_effect=UpstreamError("clio down")),
        ),
    ):
        with pytest.raises(UpstreamError, match="clio down"):
            asyncio.run(oracle_parameters.get_parameters(strict=True))
