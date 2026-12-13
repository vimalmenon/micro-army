import asyncio
from unittest.mock import AsyncMock, patch

import oracle_scope
import pytest
import scope_validation as sv
from athena_client import UpstreamError
from scope_validation import (
    ScopeConflictError,
    build_scope_conflicts,
    compute_removed_features,
)


def test_compute_removed_features_in_scope_and_out_of_scope():
    assert compute_removed_features(["a", "b"], ["a"], ["b", "c"]) == ["b"]
    assert compute_removed_features(["a", "b"], ["a", "b"], ["z"]) == []


def test_feature_keywords_strips_stopwords():
    assert sv._feature_keywords("admin console") == ["admin", "console"]
    assert sv._feature_keywords("Kubernetes (Olympus k3s) cluster") == [
        "kubernetes",
        "olympus",
        "k3s",
        "cluster",
    ]


def test_story_matches_feature_by_title():
    story = {
        "title": "Add payments gateway",
        "labels": [],
        "identifier": "COM-1",
        "state": "In Progress",
    }

    assert sv._story_matches_feature(story, "payments") is True
    assert sv._story_matches_feature(story, "billing") is False


def test_build_scope_conflicts_orphans_inflight():
    backlog = [
        {
            "identifier": "COM-1",
            "title": "Add payments gateway",
            "state": "In Progress",
            "labels": [],
        }
    ]

    result = build_scope_conflicts(["payments", "admin"], ["admin"], [], backlog)

    assert result["conflicts"][0]["feature"] == "payments"
    assert result["conflicts"][0]["conflicting_story_ids"] == ["COM-1"]
    assert result["warnings"] == []
    assert result["archived_story_ids"] == []


def test_build_scope_conflicts_warns_archived_only():
    backlog = [
        {
            "identifier": "COM-1",
            "title": "Add payments gateway",
            "state": "Done",
            "labels": [],
        }
    ]

    result = build_scope_conflicts(["payments", "admin"], ["admin"], [], backlog)

    assert result["conflicts"] == []
    assert result["warnings"][0]["feature"] == "payments"
    assert result["warnings"][0]["archived_story_ids"] == ["COM-1"]
    assert result["archived_story_ids"] == ["COM-1"]


def test_build_scope_conflicts_no_removal_empty():
    assert build_scope_conflicts(["a", "b"], ["a", "b"], ["z"], []) == {
        "conflicts": [],
        "warnings": [],
        "archived_story_ids": [],
    }


def test_validate_no_removal_skips_backlog():
    get_backlog = AsyncMock()
    with patch.object(sv, "get_backlog", new=get_backlog):
        result = asyncio.run(sv.validate_scope_change(["a"], ["a"], []))

    assert result == {"conflicts": [], "warnings": [], "archived_story_ids": []}
    get_backlog.assert_not_awaited()


def test_validate_orphan_inflight_raises_conflict():
    get_backlog = AsyncMock(
        return_value=[
            {
                "identifier": "COM-1",
                "title": "Add payments gateway",
                "state": "In Progress",
                "labels": [],
            }
        ]
    )
    with patch.object(sv, "get_backlog", new=get_backlog), pytest.raises(
        ScopeConflictError
    ) as excinfo:
        asyncio.run(sv.validate_scope_change(["payments"], [], []))

    assert excinfo.value.conflicts[0]["conflicting_story_ids"] == ["COM-1"]


def test_validate_removal_zero_active_returns_warning():
    get_backlog = AsyncMock(
        return_value=[
            {
                "identifier": "COM-2",
                "title": "Add payments gateway",
                "state": "Done",
                "labels": [],
            }
        ]
    )
    with patch.object(sv, "get_backlog", new=get_backlog):
        result = asyncio.run(sv.validate_scope_change(["payments"], [], []))

    assert result["conflicts"] == []
    assert result["warnings"][0]["feature"] == "payments"
    assert result["archived_story_ids"] == ["COM-2"]


def test_validate_upstream_failure_rejects():
    with patch.object(
        sv, "get_backlog", new=AsyncMock(side_effect=UpstreamError("down"))
    ), pytest.raises(ScopeConflictError):
        asyncio.run(sv.validate_scope_change(["payments"], [], []))


def test_set_scope_attaches_warnings():
    current = {
        "scope_text": "x",
        "in_scope": ["a", "b"],
        "out_of_scope": ["z"],
        "version": 0,
        "updated_at": None,
        "updated_by": "admin",
        "history": [],
    }
    persisted = {
        "scope_text": "new",
        "in_scope": ["a"],
        "out_of_scope": ["z"],
        "version": 1,
        "updated_at": "2025",
        "updated_by": "admin",
        "history": [],
    }
    validate_scope_change = AsyncMock(
        return_value={
            "conflicts": [],
            "warnings": [
                {
                    "feature": "b",
                    "archived_story_ids": ["COM-9"],
                    "message": "removed",
                }
            ],
            "archived_story_ids": ["COM-9"],
        }
    )
    with patch.object(
        oracle_scope, "get_scope", new=AsyncMock(return_value=current)
    ), patch.object(
        oracle_scope, "validate_scope_change", new=validate_scope_change
    ), patch.object(
        oracle_scope, "put_item", new=AsyncMock(return_value=persisted)
    ):
        result = asyncio.run(oracle_scope.set_scope("new", in_scope=["a"]))

    assert result["warnings"][0]["feature"] == "b"
    assert result["archived_story_ids"] == ["COM-9"]
    assert validate_scope_change.await_args.args == (["a", "b"], ["a"], ["z"])


def test_set_scope_conflict_propagates():
    current = {
        "scope_text": "x",
        "in_scope": ["a", "b"],
        "out_of_scope": ["z"],
        "version": 0,
        "updated_at": None,
        "updated_by": "admin",
        "history": [],
    }
    with patch.object(
        oracle_scope, "get_scope", new=AsyncMock(return_value=current)
    ), patch.object(
        oracle_scope,
        "validate_scope_change",
        new=AsyncMock(side_effect=ScopeConflictError([], "boom")),
    ), pytest.raises(
        ScopeConflictError
    ):
        asyncio.run(oracle_scope.set_scope("new", in_scope=["a"]))


def test_scope_validation_error_model_serializes():
    from sophia_models import ScopeConflict, ScopeValidationError

    err = ScopeValidationError(
        conflicts=[
            ScopeConflict(
                feature="payments",
                conflicting_story_ids=["COM-1"],
                message="x",
            )
        ],
        message="scope change would orphan in-flight stories",
    )

    assert err.model_dump()["conflicts"][0]["conflicting_story_ids"] == ["COM-1"]
