"""Tests for Oracle scope drift detection."""

import asyncio
from unittest.mock import AsyncMock, patch

from scope_drift import detect_scope_drift, run_scope_drift_check


def test_in_scope_no_stories_flagged():
    result = detect_scope_drift(
        {"in_scope": ["Blog Writer"], "out_of_scope": []},
        {},
    )

    assert result == {
        "dormant_features": [{"feature": "Blog Writer"}],
        "out_of_scope_stories": [],
    }


def test_out_of_scope_story_flagged():
    result = detect_scope_drift(
        {"in_scope": [], "out_of_scope": ["Marketing"]},
        {"COM-1": "Marketing"},
    )

    assert result == {
        "dormant_features": [],
        "out_of_scope_stories": [{"identifier": "COM-1", "feature": "Marketing"}],
    }


def test_clean_scope_has_no_findings():
    result = detect_scope_drift(
        {"in_scope": ["Blog Writer"], "out_of_scope": []},
        {"COM-1": "Blog Writer"},
    )

    assert result == {"dormant_features": [], "out_of_scope_stories": []}


def test_alias_mapping():
    result = detect_scope_drift(
        {"in_scope": ["the PO"], "out_of_scope": []},
        {},
    )

    assert result["dormant_features"] == [{"feature": "Product Owner"}]


def test_non_feature_scope_entries_skipped():
    result = detect_scope_drift(
        {"in_scope": ["admin console", "microservices"], "out_of_scope": []},
        {},
    )

    assert result["dormant_features"] == []


def test_missing_data_fails_soft():
    expected = {"dormant_features": [], "out_of_scope_stories": []}

    assert detect_scope_drift(None, None) == expected
    assert detect_scope_drift({}, {}) == expected
    assert (
        detect_scope_drift(
            {"in_scope": None, "out_of_scope": None},
            None,
        )
        == expected
    )


def test_run_scope_drift_check_happy_path():
    with (
        patch(
            "scope_drift.get_scope",
            new=AsyncMock(
                return_value={
                    "version": 5,
                    "in_scope": ["Blog Writer"],
                    "out_of_scope": [],
                }
            ),
        ),
        patch("scope_drift.list_story_features", new=AsyncMock(return_value={})),
    ):
        result = asyncio.run(run_scope_drift_check())

    assert result["scope_version"] == 5
    assert result["total_classified_stories"] == 0
    assert result["dormant_features"] == [{"feature": "Blog Writer"}]
    assert result["error"] is None


def test_run_scope_drift_check_fails_soft():
    with patch(
        "scope_drift.get_scope",
        new=AsyncMock(side_effect=Exception("boom")),
    ):
        result = asyncio.run(run_scope_drift_check())

    assert result["error"] is not None
    assert result["dormant_features"] == []
    assert result["out_of_scope_stories"] == []
